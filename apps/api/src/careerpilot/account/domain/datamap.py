"""What a data export contains (ADR-0016).

Every table that holds a user's rows is listed here: exported (minus the columns named), or
not exported with a reason. A test reads the live schema and fails when a table with a
`user_id` column is in neither list, so a new table cannot be forgotten.
"""

from collections.abc import Mapping

EXPORT_FORMAT = "careerpilot-export/1"

# table -> columns left out of the export (secrets, internal storage paths, hash chain)
EXPORTED: Mapping[str, frozenset[str]] = {
    "users": frozenset({"password_hash"}),
    "user_identities": frozenset(),
    "sessions": frozenset({"token_hash", "csrf_hash"}),
    "profiles": frozenset(),
    "job_preferences": frozenset(),
    "facts": frozenset(),
    "fact_revisions": frozenset(),
    "fact_suggestions": frozenset(),
    "documents": frozenset(),
    "document_versions": frozenset({"storage_key", "text_key"}),
    "ai_consents": frozenset(),
    "extraction_runs": frozenset(),
    "llm_calls": frozenset(),
    "job_boards": frozenset(),
    "discovery_runs": frozenset(),
    "job_postings": frozenset({"simhash", "fingerprint", "company_norm"}),
    "job_sightings": frozenset(),
    "match_settings": frozenset(),
    "match_results": frozenset(),
    "application_drafts": frozenset(),
    "draft_versions": frozenset({"pdf_key"}),
    "applications": frozenset(),
    "application_events": frozenset(),
    "interviews": frozenset(),
    "application_notes": frozenset(),
    # The tokens stay out: they are secrets, and useless outside this server's keys.
    "mail_connections": frozenset({"token_ciphertext", "wrapped_key", "token_key_id"}),
    "outreach_messages": frozenset(),
    "permission_policies": frozenset(),
    "approval_requests": frozenset(),
    "workflow_runs": frozenset(),
    "workflow_steps": frozenset(),
    "outbox_events": frozenset(),
    "audit_log": frozenset({"prev_hash", "hash"}),
}

# table -> why it is not in the export (only tables with a user_id column need an entry)
NOT_EXPORTED: Mapping[str, str] = {}

# The key column that ties a row to the user (all others use user_id).
OWNER_COLUMN: Mapping[str, str] = {"users": "id"}
