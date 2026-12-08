"use client";

import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Badge, Card } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import { describeError } from "@/lib/api/client";
import {
  BOARD_KINDS,
  isRunning,
  parseBoardInput,
  runSummary,
  SOURCE_LABELS,
  sourceError,
  useBoards,
  useDiscoveryRuns,
  useFollowBoard,
  useSetBoardEnabled,
  useStartDiscovery,
  useUnfollowBoard,
  type Board,
  type BoardKind,
} from "@/lib/api/jobs";

/** Followed company boards, "Search now" and the latest search. */
export function BoardsPanel() {
  const boards = useBoards();
  const runs = useDiscoveryRuns();
  const start = useStartDiscovery();
  const latest = runs.data?.[0];
  const running = isRunning(latest) || start.isPending;
  const enabled = boards.data?.filter((b) => b.enabled).length ?? 0;

  return (
    <Card className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h2 className="text-lg font-semibold">Company boards</h2>
          <p className="text-sm text-slate-600">
            CareerPilot reads the public job boards of the companies you follow, once a day and when you ask. Only
            roles matching the target roles in your preferences are kept.
          </p>
        </div>
        <Button onClick={() => start.mutate()} disabled={running || enabled === 0}>
          {running ? "Searching…" : "Search now"}
        </Button>
      </div>
      {start.error && (
        <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {describeError(start.error)}
        </p>
      )}
      {latest && (
        <p role="status" className="text-sm text-slate-700">
          <span className="font-medium">
            {latest.trigger === "scheduled" ? "Daily search" : "Last search"}{" "}
            {new Date(latest.created_at).toLocaleString()}:
          </span>{" "}
          {runSummary(latest)}
        </p>
      )}
      <FollowForm />
      {boards.data?.length === 0 && <p className="text-sm text-slate-500">You do not follow any board yet.</p>}
      <ul className="divide-y divide-slate-100">
        {boards.data?.map((b) => (
          <li key={b.id}>
            <BoardRow board={b} />
          </li>
        ))}
      </ul>
    </Card>
  );
}

function FollowForm() {
  const follow = useFollowBoard();
  const [kind, setKind] = useState<BoardKind>("greenhouse");
  const [input, setInput] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const parsed = parseBoardInput(input, kind);
    setLocalError(parsed ? null : "Enter the board's address or its name, e.g. jobs.lever.co/acme or acme.");
    if (!parsed) return;
    follow.mutate(parsed, { onSuccess: () => setInput("") });
  };

  return (
    <form onSubmit={submit} className="space-y-2">
      <div className="grid gap-3 sm:grid-cols-[10rem_1fr_auto] sm:items-end">
        <div className="space-y-1">
          <Label htmlFor="board-kind">Board type</Label>
          <Select id="board-kind" value={kind} onChange={(e) => setKind(e.target.value as BoardKind)}>
            {BOARD_KINDS.map((k) => (
              <option key={k} value={k}>
                {SOURCE_LABELS[k]}
              </option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="board-token">Board address or name</Label>
          <Input
            id="board-token"
            value={input}
            maxLength={300}
            placeholder="https://boards.greenhouse.io/acme"
            onChange={(e) => setInput(e.target.value)}
          />
        </div>
        <Button type="submit" variant="secondary" disabled={follow.isPending || !input.trim()}>
          Follow
        </Button>
      </div>
      {(localError || follow.error) && (
        <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {localError ?? describeError(follow.error)}
        </p>
      )}
    </form>
  );
}

function BoardRow({ board }: { board: Board }) {
  const setEnabled = useSetBoardEnabled();
  const unfollow = useUnfollowBoard();
  const problem = sourceError(board.last_error);
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
      <div className="min-w-0 space-y-0.5">
        <div className="flex items-center gap-2">
          <span className="font-medium">{board.name}</span>
          <Badge>{SOURCE_LABELS[board.kind]}</Badge>
          {!board.enabled && <Badge tone="warn">Paused</Badge>}
        </div>
        <p className="text-xs text-slate-500">
          {board.token}
          {board.last_run_at &&
            ` · read ${new Date(board.last_run_at).toLocaleString()}` +
              (board.last_count !== null ? `, ${board.last_count} open roles` : "")}
        </p>
        {problem && <p className="text-xs text-red-700">{problem}</p>}
      </div>
      <div className="flex gap-2">
        <Button
          size="sm"
          variant="ghost"
          disabled={setEnabled.isPending}
          onClick={() => setEnabled.mutate({ id: board.id, enabled: !board.enabled })}
        >
          {board.enabled ? "Pause" : "Resume"}
        </Button>
        <Button size="sm" variant="danger" disabled={unfollow.isPending} onClick={() => unfollow.mutate(board.id)}>
          Unfollow
        </Button>
      </div>
    </div>
  );
}
