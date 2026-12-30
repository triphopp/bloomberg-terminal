"use client";

/**
 * SYSTEM STATUS — what is wrong now, our own errors of the last 24 h, and the quote
 * provider and the cloud sync with their controls.
 *
 * Both were status lights in the header until 2026-12-19. A problem is now
 * announced by the launcher's tray balloon and the backend log
 * (backend/system_status.py); this window, opened by the command STATUS, is
 * where the switch, SYNC NOW and the conflict review went.
 *
 * Mounted on every view with the window shut: `useSync` is also what refreshes
 * the book after another machine's edits came in.
 */

import type { components } from "@/lib/api-types.gen";
import { useQuery } from "@tanstack/react-query";
import { useAtom } from "jotai";
import type React from "react";
import { useEffect, useState } from "react";
import { systemStatusOpenAtom } from "../atoms/system-status";
import { useProviders } from "../hooks/useProviders";
import { useSync } from "../hooks/useSync";
import { apiGet, errorText } from "../lib/api";
import { type ThemeColors, ceresColors } from "../lib/theme-config";
import { SyncConflicts } from "./sync-conflicts";

function ago(iso: string | null): string {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

const PEER_LABEL = { in_sync: "IN SYNC", catching_up: "CATCHING UP", DIVERGED: "DIVERGED" };

function Row({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-6 py-0.5">
      <span className="opacity-60">{name}</span>
      {children}
    </div>
  );
}

function Action({
  colors,
  busy = false,
  onClick,
  children,
}: {
  colors: ThemeColors;
  busy?: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      disabled={busy}
      onClick={onClick}
      className="py-0.5 font-bold hover:opacity-70 disabled:opacity-40"
      style={{ color: colors.accent }}
    >
      {children}
    </button>
  );
}

type AppErrors = components["schemas"]["AppErrorsOut"];

/** What the tray's balloon says, in full (backend/system_status.py). */
function ProblemList() {
  const q = useQuery({
    queryKey: ["system-problems"],
    queryFn: ({ signal }) =>
      apiGet<{ ready: boolean; problems: { id: string; text: string }[] }>(
        "/api/health/status",
        signal
      ),
    staleTime: 15_000,
    refetchInterval: 30_000,
  });
  const problems = q.data?.problems ?? [];
  return (
    <section>
      <div className="pb-1 font-bold">PROBLEMS NOW</div>
      {q.error && (
        <div className="text-bb-down-soft">Could not read them — {errorText(q.error)}</div>
      )}
      {problems.map((p) => (
        <div key={p.id} className="break-words py-0.5 text-bb-warn">
          {p.text}
        </div>
      ))}
      {q.data && problems.length === 0 && (
        <div className="opacity-60">{q.data.ready ? "None." : "Not checked yet."}</div>
      )}
    </section>
  );
}

/** Problems of ours in logs/errors.jsonl — the tray says there are some, this says which. */
function ErrorList() {
  const q = useQuery({
    queryKey: ["app-errors"],
    queryFn: ({ signal }) => apiGet<AppErrors>("/api/health/errors?hours=24", signal),
    staleTime: 30_000,
    refetchInterval: 60_000,
  });
  const errors = q.data?.errors ?? [];
  return (
    <section>
      <div className="flex justify-between pb-1 font-bold">
        <span>APP ERRORS · 24H</span>
        {q.data && (
          <span className={errors.length ? "text-bb-down-soft" : "text-bb-up-soft"}>
            {errors.length || "NONE"}
          </span>
        )}
      </div>
      {q.error && (
        <div className="text-bb-down-soft">Could not read them — {errorText(q.error)}</div>
      )}
      {errors.map((e) => (
        <div key={e.id} className="py-0.5" title={e.message}>
          <div className="break-words">{e.group}</div>
          <div className="opacity-60">
            {e.level} ×{e.count} · last {e.last}
          </div>
        </div>
      ))}
      {errors.length > 0 && (
        <div className="pt-1 opacity-60">python backend/scripts/error_report.py --trace</div>
      )}
    </section>
  );
}

export function SystemStatus({ isDarkMode }: { isDarkMode: boolean }) {
  const colors = isDarkMode ? ceresColors.dark : ceresColors.light;
  const [open, setOpen] = useAtom(systemStatusOpenAtom);
  const [review, setReview] = useState(false);
  const { status: sync, pull, push, pulling, pushing } = useSync();
  const { providers, setActive, setAutoFailover, switching } = useProviders();

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Esc shuts this window; it must not also leave the view.
      e.stopPropagation();
      setOpen(false);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, setOpen]);

  if (review) return <SyncConflicts isDarkMode={isDarkMode} onClose={() => setReview(false)} />;
  if (!open) return null;

  const oplog = sync?.mode === "oplog";
  const conflicts = sync?.last_conflicts ?? 0;
  const [syncLabel, syncColor] = !sync?.enabled
    ? ["OFF", colors.textSecondary]
    : sync.diverged
      ? ["DIVERGED", colors.negative]
      : !sync.reachable
        ? ["OFFLINE", colors.negative]
        : conflicts > 0
          ? ["CONFLICT", colors.accent]
          : ["SYNCED", colors.positive];

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 font-mono text-[10px]">
      <button
        type="button"
        aria-label="Close"
        className="absolute inset-0 cursor-default"
        onClick={() => setOpen(false)}
      />
      <div
        // biome-ignore lint/a11y/useSemanticElements: <dialog> brings its own backdrop and focus rules; SyncConflicts beside it is a div too
        role="dialog"
        aria-label="System status"
        className="relative flex max-h-[80vh] w-[min(380px,94vw)] flex-col gap-3 overflow-y-auto border p-3"
        style={{ background: colors.surface, borderColor: colors.border, color: colors.text }}
      >
        <div className="flex justify-between font-bold tracking-widest">
          <span>SYSTEM STATUS</span>
          <Action colors={colors} onClick={() => setOpen(false)}>
            CLOSE
          </Action>
        </div>

        <ProblemList />

        <ErrorList />

        <section>
          <div className="pb-1 font-bold">QUOTE PROVIDER</div>
          {providers.length === 0 && <div className="opacity-60">No answer from the backend.</div>}
          {providers.map((p) => (
            <Row key={p.name} name={p.label}>
              <span className="flex gap-3">
                <span style={{ color: p.healthy ? colors.positive : colors.negative }}>
                  {p.healthy ? "OK" : "NOT ANSWERING"}
                </span>
                {p.active ? (
                  <span>ACTIVE</span>
                ) : (
                  <Action colors={colors} busy={switching} onClick={() => setActive(p.name)}>
                    USE
                  </Action>
                )}
              </span>
            </Row>
          ))}
          {providers.length > 0 && (
            <label className="flex cursor-pointer items-center gap-1.5 py-0.5">
              <input
                type="checkbox"
                checked={providers[0].auto_failover}
                onChange={(e) => setAutoFailover(e.target.checked)}
              />
              Auto-failover to the next healthy one
            </label>
          )}
        </section>

        <section>
          <div className="flex justify-between pb-1 font-bold">
            <span>CLOUD SYNC</span>
            <span style={{ color: syncColor }}>{syncLabel}</span>
          </div>
          {sync?.enabled && (
            <>
              <Row name="Device">
                <span>{sync.device}</span>
              </Row>
              {oplog ? (
                <Row name="Last sync">
                  <span>{ago(sync.last_pull)}</span>
                </Row>
              ) : (
                <>
                  <Row name="Last pull">
                    <span>{ago(sync.last_pull)}</span>
                  </Row>
                  <Row name="Last push">
                    <span>{ago(sync.last_push)}</span>
                  </Row>
                </>
              )}
              {(sync.peers ?? []).map((p) => (
                <Row key={p.device} name={p.device}>
                  <span style={{ color: p.state === "DIVERGED" ? colors.negative : undefined }}>
                    {PEER_LABEL[p.state]}
                  </span>
                </Row>
              ))}
              {sync.last_error && (
                <div className="break-all" style={{ color: colors.negative }}>
                  {sync.last_error}
                </div>
              )}
              {conflicts > 0 && !oplog && (
                <div>{conflicts} conflict row(s) preserved in conflicts/</div>
              )}
              {sync.sync_dir && <div className="break-all opacity-50">{sync.sync_dir}</div>}
              <div className="flex gap-4 pt-1">
                <Action colors={colors} busy={pulling} onClick={() => pull()}>
                  {pulling ? "SYNCING…" : oplog ? "SYNC NOW" : "PULL NOW"}
                </Action>
                {!oplog && (
                  <Action colors={colors} busy={pushing} onClick={() => push()}>
                    {pushing ? "PUSHING…" : "PUSH NOW"}
                  </Action>
                )}
                {conflicts > 0 && oplog && (
                  <Action
                    colors={colors}
                    onClick={() => {
                      setOpen(false);
                      setReview(true);
                    }}
                  >
                    REVIEW {conflicts} CONFLICT{conflicts === 1 ? "" : "S"}
                  </Action>
                )}
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
