"use client";

import { RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { THEMES_FULL_KEY } from "./constants";
import {
  NOT_MACRO,
  OTHER,
  type ThemeHistoryRun,
  type ThemePeriod,
  type ThemeShare,
  type ThemesStatus,
  themeText,
} from "./macro-themes";
import type { ThemeColors } from "./types";
import { useDropTheme, useMacroThemeHistory, useRunThemes, useThemesPower } from "./useNewsQueries";

const ARROW = { up: "▲", down: "▼", flat: "·" } as const;

const span = (p: ThemePeriod | null | undefined) =>
  p ? `${p.from.slice(5)} → ${p.to.slice(5)}` : "";

interface Pick {
  theme: ThemeShare;
  selected: string | null;
  onSelect: (theme: string | null) => void;
}

function shareTitle(s: ThemeShare): string {
  const trend = s.trend ? `\nToday vs the days before (archive, headline share): ${s.trend}` : "";
  return `${s.stories} ${s.stories === 1 ? "story" : "stories"} on this page${trend}\nClick to show only this theme`;
}

function Share({ theme: s }: { theme: ThemeShare }) {
  return (
    <span className="text-[var(--bb-text-sec)]">
      {Math.round(s.share * 100)}%{s.trend && s.trend !== "flat" ? ` ${ARROW[s.trend]}` : ""}
    </span>
  );
}

function ThemeChip({ theme: s, selected, onSelect }: Pick) {
  const on = selected === s.name;
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={() => onSelect(on ? null : s.name)}
      title={`${themeText(s)}\n${shareTitle(s)}`}
      className="hover:opacity-80 whitespace-nowrap"
    >
      <span className={on ? "text-[var(--bb-accent)] font-bold" : "text-[var(--bb-text)]"}>
        {s.name}
      </span>{" "}
      <Share theme={s} />
    </button>
  );
}

/** A theme told in full. Each sentence says on hover which headlines it rests on. */
function ThemeRow({ theme: s, selected, onSelect }: Pick) {
  const on = selected === s.name;
  return (
    <div className="flex gap-2 py-0.5">
      <span className="w-10 shrink-0 text-right text-[10px] font-mono leading-snug">
        <Share theme={s} />
      </span>
      <p className="min-w-0 text-[11px] leading-snug text-[var(--bb-text)]">
        <button
          type="button"
          aria-pressed={on}
          onClick={() => onSelect(on ? null : s.name)}
          title={shareTitle(s)}
          className={`hover:opacity-80 font-bold ${on ? "text-[var(--bb-accent)]" : "text-[var(--bb-text)]"}`}
        >
          {s.name}
        </button>
        {s.brief.length === 0 && <span className="text-[var(--bb-text-sec)]"> {s.about}</span>}
        {s.brief.map((b) => (
          <span key={b.text} title={`From:\n${b.sources.map((h) => `• ${h}`).join("\n")}`}>
            {" "}
            {b.text}
          </span>
        ))}
      </p>
    </div>
  );
}

/**
 * The week's themes over the stories on screen — share of the macro cards in each, the
 * archive's day-over-week direction beside it. Click = that theme only. OFF = one
 * line and no model call. Context for what the newswire is busy with, never a signal.
 */
export function ThemeStrip({
  shares,
  other,
  notMacro,
  macro,
  selected,
  onSelect,
  status,
  panelOpen,
  onTogglePanel,
  colors,
}: {
  shares: ThemeShare[];
  other: number;
  notMacro: number;
  macro: number;
  selected: string | null;
  onSelect: (name: string | null) => void;
  status: ThemesStatus;
  panelOpen: boolean;
  onTogglePanel: () => void;
  colors: ThemeColors;
}) {
  const power = useThemesPower();
  const running = status.running || power.isPending;
  const [full, setFull] = useState(() => {
    if (typeof window === "undefined") return true;
    return localStorage.getItem(THEMES_FULL_KEY) !== "0";
  });
  useEffect(() => {
    localStorage.setItem(THEMES_FULL_KEY, full ? "1" : "0");
  }, [full]);
  const label = "text-[9px] font-bold tracking-wider";

  if (!status.on) {
    return (
      <div
        className="shrink-0 flex items-center gap-3 px-2 py-1 border-b text-[10px] font-mono"
        style={{ borderColor: colors.border }}
      >
        <span className={label} style={{ color: colors.textSecondary }}>
          THEMES · OFF
        </span>
        <span style={{ color: colors.textSecondary }}>no model call while off</span>
        <button
          type="button"
          aria-pressed={false}
          onClick={() => power.mutate({ on: true })}
          disabled={power.isPending}
          title="Switch themes on. With no run in the last six days, the week's themes are designed at once (about a minute)."
          className={`${label} ml-auto hover:opacity-80 disabled:opacity-40`}
          style={{ color: colors.accent }}
        >
          TURN ON
        </button>
      </div>
    );
  }

  const themes = shares.filter((s) => s.stories > 0 || selected === s.name);
  // FULL tells every theme; SHORT names them, and tells the one that is picked.
  const told = full ? themes : themes.filter((s) => s.name === selected);
  // What is about none of the themes, each a filter like a theme.
  const rest = [
    {
      id: OTHER,
      show: macro > 0,
      text: `other ${Math.round((other / macro) * 100)}%`,
      title: "Macro stories about none of the themes",
    },
    {
      id: NOT_MACRO,
      show: notMacro > 0,
      text: `not macro ${notMacro}`,
      title: "Stock picks, one company's business, personal finance — not counted in any %",
    },
  ].filter((r) => r.show && shares.length > 0);
  return (
    <div className="shrink-0 border-b border-[var(--bb-border)] flex flex-col max-h-[45%]">
      <div className="shrink-0 flex items-center gap-x-3 gap-y-0.5 flex-wrap px-2 py-1 text-[10px] font-mono">
        <span className={label} style={{ color: colors.textSecondary }}>
          THEMES
        </span>
        {shares.length === 0 && (
          <span style={{ color: colors.textSecondary }}>
            {running ? "designing this week's themes…" : "no themes yet — open WEEKS → RUN NOW"}
          </span>
        )}
        {!full &&
          themes.map((s) => (
            <ThemeChip key={s.name} theme={s} selected={selected} onSelect={onSelect} />
          ))}
        {rest.map((r) => (
          <button
            key={r.id}
            type="button"
            aria-pressed={selected === r.id}
            onClick={() => onSelect(selected === r.id ? null : r.id)}
            title={r.title}
            className="hover:opacity-80 whitespace-nowrap"
            style={{ color: selected === r.id ? colors.accent : colors.textSecondary }}
          >
            {r.text}
          </button>
        ))}
        <span className="ml-auto flex items-center gap-3">
          <span style={{ color: colors.textSecondary }} title={status.schedule}>
            {running ? "running…" : status.period ? `week ${span(status.period)}` : ""}
            {!running && status.last_run && !status.last_run.ok && (
              <span style={{ color: colors.negative }}> · last run failed</span>
            )}
          </span>
          <button
            type="button"
            aria-pressed={full}
            onClick={() => setFull((v) => !v)}
            title="On: every theme with what happened. Off: names only, and the picked theme in full"
            className={`${label} hover:opacity-80 ${full ? "text-[var(--bb-accent)]" : "text-[var(--bb-text-sec)]"}`}
          >
            FULL
          </button>
          <button
            type="button"
            aria-pressed={panelOpen}
            onClick={onTogglePanel}
            title="This week's themes and their words, RUN NOW, and every week before"
            className={`${label} hover:opacity-80`}
            style={{ color: panelOpen ? colors.accent : colors.textSecondary }}
          >
            WEEKS
          </button>
          <button
            type="button"
            aria-pressed={true}
            onClick={() => power.mutate({ on: false })}
            disabled={power.isPending}
            title="Switch themes off: no weekly model call and no strip until you turn it on again"
            className={`${label} hover:opacity-80 disabled:opacity-40`}
            style={{ color: colors.textSecondary }}
          >
            OFF
          </button>
        </span>
      </div>
      {told.length > 0 && !panelOpen && (
        <div className="overflow-y-auto min-h-0 px-2 pb-1">
          {told.map((s) => (
            <ThemeRow key={s.name} theme={s} selected={selected} onSelect={onSelect} />
          ))}
        </div>
      )}
    </div>
  );
}

function Section({
  title,
  children,
  colors,
}: { title: string; children: React.ReactNode; colors: ThemeColors }) {
  return (
    <section className="space-y-1.5">
      <div className="text-[9px] font-bold tracking-wider" style={{ color: colors.textSecondary }}>
        {title}
      </div>
      {children}
    </section>
  );
}

function PastWeek({ run, colors }: { run: ThemeHistoryRun; colors: ThemeColors }) {
  const [open, setOpen] = useState(false);
  const total = run.period?.headlines ?? 0;
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="w-full text-left hover:opacity-80"
        title={open ? "Fold" : "Show each theme's description and words"}
      >
        <span className="text-[10px] font-mono font-bold" style={{ color: colors.text }}>
          {span(run.period) || run.at.slice(0, 10)}
        </span>
        <span className="text-[10px] font-mono" style={{ color: colors.textSecondary }}>
          {" "}
          · {total} headlines {open ? "▾" : "▸"}
        </span>
        <span className="block text-[10px] leading-snug" style={{ color: colors.textSecondary }}>
          {run.themes.map((t, i) => (
            <span key={t.name}>
              {i > 0 && " · "}
              <span style={{ color: colors.text }}>{t.name}</span> {t.headlines}
            </span>
          ))}
        </span>
      </button>
      {open && (
        <div className="pl-2 mt-1 space-y-1">
          {run.themes.map((t) => (
            <div key={t.name} className="text-[10px]">
              <span className="font-bold" style={{ color: colors.text }}>
                {t.name}
              </span>
              <span style={{ color: colors.textSecondary }}>
                {" "}
                — {themeText({ about: t.about, brief: t.brief ?? [] })}{" "}
                <span className="font-mono">[{t.keywords.join(" · ")}]</span>
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * WEEKS: this week's themes (as the model designed them, with the words that find them;
 * × drops a word for good, HIDE drops a theme until the next run), RUN NOW, and every
 * week before, newest first.
 */
export function ThemePanel({ status, colors }: { status: ThemesStatus; colors: ThemeColors }) {
  const drop = useDropTheme();
  const run = useRunThemes();
  const history = useMacroThemeHistory(true);
  const busy = drop.isPending;
  const running = run.isPending || status.running;
  const last = status.last_run;
  const hidden = new Set(status.hidden);
  const rejected = new Set(status.rejected);
  const past = (history.data?.runs ?? []).filter((r) => r.at !== last?.at);

  return (
    <div className="p-3 space-y-4 text-[11px]" style={{ color: colors.text }}>
      <Section title="WEEKLY RUN" colors={colors}>
        <div
          className="flex items-center gap-3 text-[10px] font-mono"
          style={{ color: colors.textSecondary }}
        >
          <button
            type="button"
            onClick={() => run.mutate()}
            disabled={running || !status.has_key || !status.enabled}
            title={
              !status.has_key
                ? "No DeepSeek key: SETTINGS (the gear) → API key"
                : !status.enabled
                  ? "Switched off: SETTINGS (the gear) → AI"
                  : "Design this week's themes now from the archived MACRO headlines — one to two minutes"
            }
            className="inline-flex items-center gap-1 text-[9px] font-bold tracking-wider hover:opacity-80 disabled:opacity-40"
            style={{ color: colors.accent }}
          >
            <RefreshCw className={`h-2.5 w-2.5 ${running ? "animate-spin" : ""}`} />
            {running ? "RUNNING…" : "RUN NOW"}
          </button>
          {last ? (
            <span>
              {last.at.replace("T", " ").slice(0, 16)} UTC · {last.model} · {last.headlines ?? 0}{" "}
              headlines
              {last.ok ? (
                <>
                  {" "}
                  · {last.themes ?? 0} themes · {last.dropped ?? 0} words dropped by the rules
                  {last.usage?.prompt_tokens != null &&
                    ` · ${last.usage.prompt_tokens.toLocaleString()} in / ${(last.usage.completion_tokens ?? 0).toLocaleString()} out tokens`}
                </>
              ) : (
                <span style={{ color: colors.negative }}> · failed: {last.error}</span>
              )}
            </span>
          ) : (
            <span>Not run yet.</span>
          )}
        </div>
        <div className="text-[10px]" style={{ color: colors.textSecondary }}>
          {status.schedule}. Each run designs the themes from nothing out of the last seven days of
          MACRO headlines, then files every headline under one theme, “other” or “not macro”; new
          ones are read as they come. The words under a theme only stand in until then. Only public
          headlines are sent.
        </div>
        {(run.error || drop.error) && (
          <div className="text-[10px]" style={{ color: colors.negative }}>
            {((run.error || drop.error) as Error).message}
          </div>
        )}
      </Section>

      <Section
        title={`THIS WEEK${status.period ? ` · ${span(status.period)} · ${status.period.covered} of ${status.period.macro ?? status.period.headlines} macro headlines in a theme` : ""}`}
        colors={colors}
      >
        {status.run_themes.length === 0 && (
          <div className="text-[10px]" style={{ color: colors.textSecondary }}>
            No themes yet — RUN NOW.
          </div>
        )}
        {status.run_themes.map((t) => {
          const off = hidden.has(t.name);
          return (
            <div key={t.name} style={{ opacity: off ? 0.45 : 1 }}>
              <div className="flex items-center gap-3">
                <span className="font-bold">{t.name}</span>
                <span className="text-[10px] font-mono" style={{ color: colors.textSecondary }}>
                  {t.headlines} headlines
                </span>
                {off ? (
                  <span
                    className="text-[9px] font-bold tracking-wider"
                    style={{ color: colors.textSecondary }}
                  >
                    HIDDEN UNTIL NEXT RUN
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => drop.mutate({ theme: t.name })}
                    disabled={busy}
                    title="Stop counting this theme until the next run"
                    className="text-[9px] font-bold tracking-wider hover:opacity-80 disabled:opacity-40"
                    style={{ color: colors.textSecondary }}
                  >
                    HIDE
                  </button>
                )}
              </div>
              <div
                className="text-[10px]"
                style={{ color: colors.textSecondary }}
                title={t.scope && `Filed by: ${t.scope}`}
              >
                {themeText({ about: t.about, brief: t.brief ?? [] })}
              </div>
              <div className="flex flex-wrap gap-x-2 text-[10px] font-mono">
                {t.keywords.map((k) =>
                  rejected.has(k) ? (
                    <span key={k} className="line-through" style={{ color: colors.textSecondary }}>
                      {k}
                    </span>
                  ) : (
                    <span key={k}>
                      {k}
                      {!off && (
                        <button
                          type="button"
                          onClick={() => drop.mutate({ theme: t.name, keyword: k })}
                          disabled={busy}
                          title={`Never use “${k}” to find this theme again`}
                          aria-label={`Drop keyword ${k}`}
                          className="ml-0.5 hover:opacity-80 disabled:opacity-40"
                          style={{ color: colors.textSecondary }}
                        >
                          ×
                        </button>
                      )}
                    </span>
                  )
                )}
              </div>
              {t.examples && t.examples.length > 0 && (
                <div
                  className="text-[10px] leading-snug mt-0.5"
                  style={{ color: colors.textSecondary }}
                >
                  {t.examples.map((e) => `“${e}”`).join("  ")}
                </div>
              )}
            </div>
          );
        })}
      </Section>

      <Section title={`WEEKS BEFORE · ${past.length}`} colors={colors}>
        {history.isLoading && (
          <div className="text-[10px]" style={{ color: colors.textSecondary }}>
            Loading…
          </div>
        )}
        {!history.isLoading && past.length === 0 && (
          <div className="text-[10px]" style={{ color: colors.textSecondary }}>
            None yet — each run is kept here.
          </div>
        )}
        {past.map((r) => (
          <PastWeek key={r.at} run={r} colors={colors} />
        ))}
      </Section>
    </div>
  );
}
