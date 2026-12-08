"""Knowledge use cases: the user's profile, preferences and professional facts.

Writes always go through here so that every change lands in the edit history, and the
provenance rules (domain/facts.py) cannot be skipped.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID

from careerpilot.knowledge.application.ports import (
    DocumentStore,
    FactRepository,
    RevisionLog,
    SuggestionRepository,
)
from careerpilot.knowledge.domain.facts import (
    MACHINE,
    USER_ORIGIN,
    Fact,
    FactFields,
    FactKind,
    Origin,
    edited_by_user,
    ensure_actor,
    ensure_agent_may_modify,
    is_agent,
    parse_fields,
    validated_by_user,
)
from careerpilot.knowledge.domain.profile import PreferenceFields, ProfileFields
from careerpilot.knowledge.domain.revisions import Entity, Operation, Revision
from careerpilot.knowledge.domain.suggestions import (
    Suggestion,
    SuggestionStatus,
    accepted_origin,
)
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import (
    ConflictError,
    NotFoundError,
    ValidationFailedError,
)
from careerpilot.shared.ids import uuid7

USER = "user"


_PLACEHOLDER_ID = UUID(int=0)  # stands in for a not-yet-created experience in validation


@dataclass(frozen=True, slots=True)
class KnowledgeRepos:
    facts: Callable[[Tx], FactRepository]
    profiles: Callable[[Tx], DocumentStore]
    preferences: Callable[[Tx], DocumentStore]
    revisions: Callable[[Tx], RevisionLog]
    suggestions: Callable[[Tx], SuggestionRepository]


@dataclass(frozen=True, slots=True)
class NewSuggestion:
    """What an agent proposes (see KnowledgeService.propose_many)."""

    kind: FactKind
    data: dict[str, Any]
    origin: Origin
    reason: str
    target_id: UUID | None = None  # a change to this fact, rather than a new one
    parent_suggestion_id: UUID | None = None  # an achievement under a pending experience
    children: tuple["NewSuggestion", ...] = ()  # achievements under this new experience


def _check_shape(item: NewSuggestion) -> None:
    if item.parent_suggestion_id is not None and (
        item.kind is not FactKind.ACHIEVEMENT or item.target_id is not None
    ):
        raise ValueError("only new achievements hang off a suggestion")


def _proposed(kind: FactKind, data: dict[str, Any], *, linked_later: bool) -> dict[str, Any]:
    """Validated data. An achievement linked later is checked as if attached, stored without."""
    if not linked_later:
        return parse_fields(kind, data).model_dump(mode="json")
    unlinked = {k: v for k, v in data.items() if k != "experience_id"}
    fields = parse_fields(kind, {**unlinked, "experience_id": str(_PLACEHOLDER_ID)})
    return {k: v for k, v in fields.model_dump(mode="json").items() if k != "experience_id"}


@dataclass(slots=True)
class KnowledgeService:
    tx: TxFactory
    repos: KnowledgeRepos
    clock: Clock = utcnow

    # --- profile & preferences ---------------------------------------------------------

    async def get_profile(self, user_id: UUID) -> ProfileFields:
        async with self.tx(user_id) as tx:
            data = await self.repos.profiles(tx).get(user_id)
        return ProfileFields.model_validate(data or {})

    async def put_profile(self, user_id: UUID, fields: ProfileFields) -> ProfileFields:
        await self._put_document(user_id, Entity.PROFILE, fields.model_dump(mode="json"))
        return fields

    async def get_preferences(self, user_id: UUID) -> PreferenceFields:
        async with self.tx(user_id) as tx:
            data = await self.repos.preferences(tx).get(user_id)
        return PreferenceFields.model_validate(data or {})

    async def put_preferences(self, user_id: UUID, fields: PreferenceFields) -> PreferenceFields:
        await self._put_document(user_id, Entity.PREFERENCES, fields.model_dump(mode="json"))
        return fields

    async def _put_document(self, user_id: UUID, entity: Entity, data: dict[str, Any]) -> None:
        async with self.tx(user_id) as tx:
            store = (
                self.repos.profiles(tx) if entity is Entity.PROFILE else self.repos.preferences(tx)
            )
            before = await store.get(user_id)
            if before == data:
                return  # no-op saves leave no history
            await store.put(user_id, data)
            op = Operation.CREATE if before is None else Operation.UPDATE
            await self.repos.revisions(tx).append(
                user_id, Revision(entity, user_id, op, before, data, USER)
            )

    # --- facts (user) ------------------------------------------------------------------

    async def list_facts(self, user_id: UUID, kind: FactKind | None = None) -> list[Fact]:
        async with self.tx(user_id) as tx:
            return await self.repos.facts(tx).list_facts(kind)

    async def get_fact(self, user_id: UUID, fact_id: UUID, kind: FactKind | None = None) -> Fact:
        async with self.tx(user_id) as tx:
            return await self._load(tx, fact_id, kind)

    async def create_fact(self, user_id: UUID, kind: FactKind, data: dict[str, Any]) -> Fact:
        fields = parse_fields(kind, data)
        async with self.tx(user_id) as tx:
            return await self._insert(tx, user_id, kind, fields, USER_ORIGIN, USER)

    async def update_fact(
        self, user_id: UUID, kind: FactKind, fact_id: UUID, data: dict[str, Any]
    ) -> Fact:
        fields = parse_fields(kind, data)
        async with self.tx(user_id) as tx:
            fact = await self._load(tx, fact_id, kind)
            if fields == fact.fields:
                return fact
            now = self.clock()
            updated = replace(
                fact, fields=fields, origin=edited_by_user(fact.origin, now), updated_at=now
            )
            await self._check_parent(tx, updated)
            await self.repos.facts(tx).update(updated)
            await self._log(tx, fact, updated, Operation.UPDATE, USER)
            return updated

    async def validate_fact(self, user_id: UUID, kind: FactKind, fact_id: UUID) -> Fact:
        """The user confirms a machine-made fact as it is."""
        async with self.tx(user_id) as tx:
            fact = await self._load(tx, fact_id, kind)
            origin = validated_by_user(fact.origin, self.clock())
            if origin == fact.origin:
                return fact
            updated = replace(fact, origin=origin, updated_at=self.clock())
            await self.repos.facts(tx).update(updated)
            await self._log(tx, fact, updated, Operation.VALIDATE, USER)
            return updated

    async def delete_fact(self, user_id: UUID, kind: FactKind, fact_id: UUID) -> None:
        async with self.tx(user_id) as tx:
            fact = await self._load(tx, fact_id, kind)
            facts = self.repos.facts(tx)
            # Children (achievements) go too; each deletion is in the history.
            for child in await facts.children(fact.id):
                await self._log(tx, child, None, Operation.DELETE, USER, "parent deleted")
            await facts.delete(fact.id)
            await self._log(tx, fact, None, Operation.DELETE, USER)

    async def history(self, user_id: UUID, entity: Entity, entity_id: UUID) -> list[Revision]:
        async with self.tx(user_id) as tx:
            return await self.repos.revisions(tx).for_entity(entity, entity_id, 200)

    # --- agents ------------------------------------------------------------------------

    async def propose(
        self,
        user_id: UUID,
        kind: FactKind,
        data: dict[str, Any],
        *,
        origin: Origin,
        reason: str,
        actor: str,
        target_id: UUID | None = None,
        parent_suggestion_id: UUID | None = None,
    ) -> Suggestion:
        """An agent proposes a new fact, or a change to one; the user decides.

        With `parent_suggestion_id`, an achievement is proposed under a suggested (not yet
        accepted) experience: it is validated as if attached, and stored without the link.
        """
        item = NewSuggestion(kind, data, origin, reason, target_id, parent_suggestion_id)
        return (await self.propose_many(user_id, [item], actor=actor))[0]

    async def propose_many(
        self, user_id: UUID, items: list["NewSuggestion"], *, actor: str
    ) -> list[Suggestion]:
        """Several suggestions in one transaction: all are stored, or none.

        A new experience may carry `children` (its achievements), proposed under it.
        """
        if not is_agent(ensure_actor(actor)):
            raise ValueError("only agents make suggestions")
        for item in items:
            _check_shape(item)
            for child in item.children:
                if item.kind is not FactKind.EXPERIENCE or item.target_id is not None:
                    raise ValueError("only a new experience carries achievements")
                if child.kind is not FactKind.ACHIEVEMENT or child.children:
                    raise ValueError("an experience carries achievements only")
        created: list[Suggestion] = []
        async with self.tx(user_id) as tx:
            repo = self.repos.suggestions(tx)
            for item in items:
                if item.parent_suggestion_id is not None:
                    parent = await self._suggestion(tx, item.parent_suggestion_id)
                    if parent.kind is not FactKind.EXPERIENCE or parent.target_id is not None:
                        raise ValueError("an achievement's parent suggestion is a new experience")
                if item.target_id is not None:
                    await self._load(tx, item.target_id, item.kind)
                head = self._suggestion_from(user_id, item, actor, item.parent_suggestion_id)
                await repo.add(head)
                created.append(head)
                for child in item.children:
                    suggestion = self._suggestion_from(user_id, child, actor, head.id)
                    await repo.add(suggestion)
                    created.append(suggestion)
        return created

    def _suggestion_from(
        self, user_id: UUID, item: "NewSuggestion", actor: str, parent_id: UUID | None
    ) -> Suggestion:
        return Suggestion(
            id=uuid7(),
            user_id=user_id,
            kind=item.kind,
            target_id=item.target_id,
            proposed=_proposed(item.kind, item.data, linked_later=parent_id is not None),
            reason=item.reason[:500],
            origin=item.origin,
            created_by=actor,
            status=SuggestionStatus.PENDING,
            created_at=self.clock(),
            parent_suggestion_id=parent_id,
        )

    async def agent_update(
        self, user_id: UUID, fact_id: UUID, data: dict[str, Any], *, origin: Origin, actor: str
    ) -> Fact:
        """Agents may refresh facts that are still machine-made, never the user's own."""
        if not is_agent(ensure_actor(actor)) or origin.provenance not in MACHINE:
            raise ValueError("agent updates carry an agent actor and a machine provenance")
        async with self.tx(user_id) as tx:
            fact = await self._load(tx, fact_id, None)
            ensure_agent_may_modify(fact)
            fields = parse_fields(fact.kind, data)
            updated = replace(fact, fields=fields, origin=origin, updated_at=self.clock())
            await self._check_parent(tx, updated)
            await self.repos.facts(tx).update(updated)
            await self._log(tx, fact, updated, Operation.UPDATE, actor)
            return updated

    # --- suggestions (user decisions) --------------------------------------------------

    async def list_suggestions(
        self, user_id: UUID, status: SuggestionStatus | None = SuggestionStatus.PENDING
    ) -> list[Suggestion]:
        async with self.tx(user_id) as tx:
            return await self.repos.suggestions(tx).list_suggestions(status)

    async def accept_suggestion(
        self, user_id: UUID, suggestion_id: UUID, edited: dict[str, Any] | None = None
    ) -> Fact:
        """Accept as proposed, or with the user's edits. The fact becomes user_validated."""
        async with self.tx(user_id) as tx:
            suggestion = await self._suggestion(tx, suggestion_id)
            if suggestion.status is not SuggestionStatus.PENDING:
                raise ConflictError(
                    "This suggestion was already decided", code="SUGGESTION_DECIDED"
                )
            data = dict(edited if edited is not None else suggestion.proposed)
            if suggestion.parent_suggestion_id is not None:
                parent = await self._suggestion(tx, suggestion.parent_suggestion_id)
                if parent.status is not SuggestionStatus.ACCEPTED or parent.fact_id is None:
                    raise ConflictError(
                        "Accept the experience this achievement belongs to first",
                        code="SUGGESTION_PARENT_PENDING",
                    )
                data["experience_id"] = str(parent.fact_id)
            fields = parse_fields(suggestion.kind, data)
            now = self.clock()
            origin = accepted_origin(suggestion, now)
            reason = f"suggestion {suggestion.id} accepted"
            if suggestion.target_id is None:
                fact = await self._insert(
                    tx, user_id, suggestion.kind, fields, origin, USER, reason
                )
            else:
                current = await self._load(tx, suggestion.target_id, suggestion.kind)
                fact = replace(current, fields=fields, origin=origin, updated_at=now)
                await self._check_parent(tx, fact)
                await self.repos.facts(tx).update(fact)
                await self._log(tx, current, fact, Operation.UPDATE, USER, reason)
            decided = suggestion.decide(SuggestionStatus.ACCEPTED, now, fact.id)
            if not await self.repos.suggestions(tx).save_decision(decided):
                raise ConflictError(
                    "This suggestion was already decided", code="SUGGESTION_DECIDED"
                )
            return fact

    async def reject_suggestion(self, user_id: UUID, suggestion_id: UUID) -> Suggestion:
        async with self.tx(user_id) as tx:
            suggestion = await self._suggestion(tx, suggestion_id)
            now = self.clock()
            decided = suggestion.decide(SuggestionStatus.REJECTED, now)
            if not await self.repos.suggestions(tx).save_decision(decided):
                raise ConflictError(
                    "This suggestion was already decided", code="SUGGESTION_DECIDED"
                )
            # Rejecting a suggested experience rejects the achievements proposed under it.
            repo = self.repos.suggestions(tx)
            for child in await repo.list_suggestions(SuggestionStatus.PENDING):
                if child.parent_suggestion_id == suggestion.id:
                    await repo.save_decision(child.decide(SuggestionStatus.REJECTED, now))
            return decided

    # --- helpers -------------------------------------------------------------------------

    async def _load(self, tx: Tx, fact_id: UUID, kind: FactKind | None) -> Fact:
        fact = await self.repos.facts(tx).get(fact_id)
        if fact is None or (kind is not None and fact.kind is not kind):
            raise NotFoundError("Fact not found", code="FACT_NOT_FOUND")
        return fact

    async def _suggestion(self, tx: Tx, suggestion_id: UUID) -> Suggestion:
        suggestion = await self.repos.suggestions(tx).get(suggestion_id)
        if suggestion is None:
            raise NotFoundError("Suggestion not found", code="SUGGESTION_NOT_FOUND")
        return suggestion

    async def _check_parent(self, tx: Tx, fact: Fact) -> None:
        """An achievement must belong to one of the same user's experiences."""
        parent_id = fact.fields.parent_id()
        if parent_id is None:
            return
        parent = await self.repos.facts(tx).get(parent_id)  # RLS: other users' rows are invisible
        if parent is None or parent.kind is not FactKind.EXPERIENCE:
            raise ValidationFailedError(
                "experience_id must be one of your experiences", code="FACT_INVALID"
            )

    async def _insert(
        self,
        tx: Tx,
        user_id: UUID,
        kind: FactKind,
        fields: FactFields,
        origin: Origin,
        actor: str,
        reason: str | None = None,
    ) -> Fact:
        now = self.clock()
        fact = Fact(uuid7(), user_id, kind, fields, origin, now, now)
        await self._check_parent(tx, fact)
        await self.repos.facts(tx).add(fact)
        await self._log(tx, None, fact, Operation.CREATE, actor, reason)
        return fact

    async def _log(
        self,
        tx: Tx,
        before: Fact | None,
        after: Fact | None,
        op: Operation,
        actor: str,
        reason: str | None = None,
    ) -> None:
        subject = after or before
        if subject is None:
            raise ValueError("a revision needs a before or an after state")
        await self.repos.revisions(tx).append(
            subject.user_id,
            Revision(
                Entity.FACT,
                subject.id,
                op,
                before.snapshot() if before else None,
                after.snapshot() if after else None,
                ensure_actor(actor),
                reason,
            ),
        )
