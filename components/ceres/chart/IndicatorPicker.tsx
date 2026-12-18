"use client";

import { Check, ChevronDown, ChevronRight, Eye, EyeOff, Plus, Search, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { BollingerFitSummary } from "./BollingerFitSummary";
import { MaLinesEditor } from "./MaLinesEditor";
import { type ColorKeyItem, bbVolumeColorKey, readBbVolumeSettings } from "./bb-volume-overlay";
import { resolveBollingerParameters } from "./bollinger-fit";
import { INDICATOR_REGISTRY } from "./indicators";
import { ATR_REGIME_COLORS, latestAtrRegime, validAtrInputs } from "./indicators/atr";
import { VOLUME_HEAT_ID, VOLUME_HEAT_KEY } from "./indicators/volume-heat";
import { type ChipItem, groupChipItems, isMaEntry, maInstancesOf } from "./ma-lines";
import type { ChartColors, ChartIndicator, IndicatorRegistryEntry, OhlcvBar } from "./types";

interface IndicatorPickerProps {
  colors: ChartColors;
  activeIndicators: ChartIndicator[];
  onAdd: (
    entry: IndicatorRegistryEntry,
    config?: Record<string, number | boolean | string>
  ) => void;
  onRemove: (indicatorId: string) => void;
  /**
   * Re-edit an active instance in place — what the ⚙ editor calls on apply.
   * Omit and the editor falls back to `onAdd` (which stacks a second copy of an
   * overlay whose id carries its params).
   */
  onReplace?: (
    indicatorId: string,
    entry: IndicatorRegistryEntry,
    config?: Record<string, number | boolean | string>
  ) => void;
  /** Unit lookback windows are entered in. Omit to hide the unit switch. */
  windowUnit?: "bars" | "days";
  onToggleWindowUnit?: () => void;
  /** Same immutable bars as ModularChart, used for Bollinger/ATR diagnostics. */
  data?: OhlcvBar[];
  /** Keep active chips on one scrollable line when embedded in a chart toolbar. */
  compact?: boolean;
  /**
   * Render the active-indicator chips into this element instead of beside the
   * add button (e.g. a hover legend over the chart). Passing the prop at all
   * moves them — `null` while the target isn't mounted hides them.
   */
  chipsTarget?: HTMLElement | null;
  /**
   * Indicators that stay set up but are not drawn. With `onToggleHidden` each
   * chip gets an eye (open = drawn, crossed = hidden); omit both and there is
   * no eye.
   */
  hiddenIds?: ReadonlySet<string>;
  onToggleHidden?: (indicatorId: string) => void;
  /** Hide all / show all — the eye beside INDICATOR, shown with 2+ indicators. */
  onSetAllHidden?: (hide: boolean) => void;
}

const NO_HIDDEN: ReadonlySet<string> = new Set();

const EMPTY_BARS: OhlcvBar[] = [];
const isBollingerEntry = (id: string) => id === "bollinger" || id === "bollinger-b";
function bollingerEntryId(ind: ChartIndicator): string | null {
  if (/^bb-b-\d/.test(ind.id)) return "bollinger-b";
  if (/^bb-\d/.test(ind.id)) return "bollinger";
  return null;
}
/** BB / ATR: own validation, own APPLY button, and number fields may sit empty while typing. */
const hasSettings = (id: string) => isBollingerEntry(id) || id === "atr-regime";
/** Registry entry an active instance came from — stamped by useChartIndicators. */
const entryIdOf = (ind: ChartIndicator): string | null =>
  (ind.config.entryId as string | undefined) ??
  (ind.id === "atr-regime" ? ind.id : bollingerEntryId(ind));
const ENTRY_BY_ID = new Map(INDICATOR_REGISTRY.map((e) => [e.id, e]));
/** The entry behind an instance, when it has anything to edit. */
function editableEntry(ind: ChartIndicator): IndicatorRegistryEntry | null {
  const id = entryIdOf(ind);
  const entry = id ? ENTRY_BY_ID.get(id) : undefined;
  return entry && entry.defaultParams.length > 0 ? entry : null;
}
const ATR_STATE_LABEL = { accumulate: "ACCUMULATE", avoid: "AVOID", unknown: "NO SIGNAL" };

const ATR_KEY: ColorKeyItem[] = [
  { color: ATR_REGIME_COLORS.accumulate, label: "accumulate · low ATR% + uptrend" },
  { color: ATR_REGIME_COLORS.avoid, label: "avoid · filter not met" },
  { color: ATR_REGIME_COLORS.unknown, label: "no signal · history short" },
];

/** Colour key for an indicator whose colours carry meaning, else empty. */
function colorKeyFor(ind: ChartIndicator): ColorKeyItem[] {
  if (ind.id === "atr-regime") return ATR_KEY;
  if (/^bb-\d/.test(ind.id)) return bbVolumeColorKey(readBbVolumeSettings(ind.config));
  if (ind.id === VOLUME_HEAT_ID) return VOLUME_HEAT_KEY;
  return [];
}

function ColorKey({ items, muted }: { items: ColorKeyItem[]; muted: string }) {
  return (
    <div
      className="flex flex-col items-end gap-px pr-0.5 text-[8px] font-mono"
      style={{ color: muted }}
    >
      {items.map((k) => (
        <div key={`${k.color}-${k.label}`} className="flex items-center gap-1 whitespace-nowrap">
          <span>{k.label}</span>
          {k.line ? (
            <span
              className="inline-block w-2.5"
              style={{ borderTop: `1px ${k.line} ${k.color}` }}
            />
          ) : (
            <span className="inline-block h-2 w-1.5" style={{ background: k.color }} />
          )}
        </div>
      ))}
    </div>
  );
}

/** Hide all / show all. */
function AllEye({
  allHidden,
  onSet,
  on,
  off,
}: { allHidden: boolean; onSet: (hide: boolean) => void; on: string; off: string }) {
  return (
    <button
      type="button"
      onClick={() => onSet(!allHidden)}
      className="shrink-0 flex items-center px-0.5 py-0.5 hover:opacity-70"
      style={{ color: allHidden ? off : on }}
      aria-pressed={allHidden}
      aria-label={allHidden ? "Show all indicators" : "Hide all indicators"}
      title={allHidden ? "Show all indicators" : "Hide all indicators — settings kept"}
    >
      {allHidden ? <EyeOff className="h-3 w-3" /> : <Eye className="h-3 w-3" />}
    </button>
  );
}

const CATEGORY_LABELS: Record<string, string> = {
  trend: "Trend",
  momentum: "Momentum",
  volatility: "Volatility",
  volume: "Volume",
  custom: "Custom",
};

const CATEGORY_ORDER = ["trend", "momentum", "volatility", "volume", "custom"];

export function IndicatorPicker({
  colors,
  activeIndicators,
  onAdd,
  onRemove,
  onReplace,
  windowUnit = "bars",
  onToggleWindowUnit,
  data = EMPTY_BARS,
  compact = false,
  chipsTarget,
  hiddenIds = NO_HIDDEN,
  onToggleHidden,
  onSetAllHidden,
}: IndicatorPickerProps) {
  const chipsElsewhere = chipsTarget !== undefined;
  const [isOpen, setIsOpen] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  /** Set while the ⚙ editor is open on an active instance; apply replaces it. */
  const [editing, setEditing] = useState<{ entryId: string; instanceId: string } | null>(null);
  const [query, setQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<string | null>(null);
  const [paramValues, setParamValues] = useState<Record<string, Record<string, number | string>>>(
    {}
  );
  const dropdownRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [menuPos, setMenuPos] = useState({ left: 0, top: 0 });

  useEffect(() => {
    if (!isOpen) return;
    const ownerDocument = dropdownRef.current?.ownerDocument ?? document;
    const handler = (e: MouseEvent) => {
      if (
        !dropdownRef.current?.contains(e.target as Node) &&
        !menuRef.current?.contains(e.target as Node)
      ) {
        setIsOpen(false);
        setExpandedId(null);
        setEditing(null);
      }
    };
    ownerDocument.addEventListener("mousedown", handler);
    return () => ownerDocument.removeEventListener("mousedown", handler);
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const ownerWindow = dropdownRef.current?.ownerDocument.defaultView ?? window;
    const position = () => {
      const rect = triggerRef.current?.getBoundingClientRect();
      if (rect)
        setMenuPos({
          left: Math.max(4, Math.min(rect.left, ownerWindow.innerWidth - 248)),
          top: rect.bottom + 4,
        });
    };
    position();
    ownerWindow.addEventListener("resize", position);
    ownerWindow.addEventListener("scroll", position, true);
    return () => {
      ownerWindow.removeEventListener("resize", position);
      ownerWindow.removeEventListener("scroll", position, true);
    };
  }, [isOpen]);

  // Focus after opening. The add button resets filters; a BB settings shortcut
  // deliberately filters to the indicator being edited.
  useEffect(() => {
    if (!isOpen) return;
    searchRef.current?.focus();
  }, [isOpen]);

  const q = query.trim().toLowerCase();
  const matches = INDICATOR_REGISTRY.filter(
    (e) =>
      (!categoryFilter || e.category === categoryFilter) &&
      (!q || e.name.toLowerCase().includes(q) || e.id.toLowerCase().includes(q))
  );
  const grouped = CATEGORY_ORDER.map((cat) => ({
    category: cat,
    label: CATEGORY_LABELS[cat] ?? cat,
    items: matches.filter((e) => e.category === cat),
  })).filter((g) => g.items.length > 0);

  // Categories that exist at all — the chips stay stable while typing so the row
  // doesn't reflow underneath the pointer.
  const categories = CATEGORY_ORDER.filter((cat) =>
    INDICATOR_REGISTRY.some((e) => e.category === cat)
  );

  function getParams(entry: IndicatorRegistryEntry): Record<string, number | string> {
    const saved = paramValues[entry.id];
    const defaults: Record<string, number | string> = {};
    for (const p of entry.defaultParams) {
      const v = p.default;
      defaults[p.key] = typeof v === "boolean" ? (v ? 1 : 0) : v;
    }
    // The instance under edit, else the first active one of this entry, so
    // the form opens on what's on the chart rather than on the defaults.
    const active =
      editing?.entryId === entry.id
        ? activeIndicators.find((ind) => ind.id === editing.instanceId)
        : activeIndicators.find((ind) => entryIdOf(ind) === entry.id);
    return { ...defaults, ...(active?.config.inputParams ?? {}), ...saved };
  }

  function handleAdd(entry: IndicatorRegistryEntry) {
    if (entry.defaultParams.length === 0) {
      onAdd(entry);
      return;
    }
    // EMA / SMA: the lines editor has its own APPLY — the name only opens/closes it.
    if (isMaEntry(entry.id)) {
      setExpandedId(expandedId === entry.id ? null : entry.id);
      setEditing(null);
      return;
    }
    if (expandedId === entry.id) {
      if (isBollingerEntry(entry.id) && !validBollingerParams(getParams(entry))) return;
      if (entry.id === "atr-regime" && !validAtrInputs(getParams(entry))) return;
      const params = getParams(entry) as Record<string, number | boolean | string>;
      if (editing?.entryId === entry.id && onReplace) onReplace(editing.instanceId, entry, params);
      else onAdd(entry, params);
      setExpandedId(null);
      setEditing(null);
    } else {
      setExpandedId(entry.id);
    }
  }

  function validBollingerParams(params: Record<string, number | string>) {
    const n = Number(params.period);
    const k = Number(params.stdDev);
    const cost = Number(params.fitCostBps);
    return (
      params.fitCostBps !== "" &&
      Number.isInteger(n) &&
      n >= 5 &&
      n <= 200 &&
      Number.isFinite(k) &&
      k >= 0.5 &&
      k <= 4 &&
      Number.isFinite(cost) &&
      cost >= 0 &&
      cost <= 100
    );
  }

  function openIndicatorSettings(ind: ChartIndicator) {
    const entry = editableEntry(ind);
    if (!entry) return;
    setParamValues((prev) => ({ ...prev, [entry.id]: ind.config.inputParams ?? {} }));
    setEditing({ entryId: entry.id, instanceId: ind.id });
    setIsOpen(true);
    setQuery(entry.name);
    setCategoryFilter(entry.category);
    setExpandedId(entry.id);
  }

  function setParam(entryId: string, key: string, value: number | string) {
    setParamValues((prev) => ({
      ...prev,
      [entryId]: { ...(prev[entryId] ?? {}), [key]: value },
    }));
  }

  const renderChip = (ind: ChartIndicator) => {
    const isBB = bollingerEntryId(ind) != null;
    const isATR = ind.id === "atr-regime";
    const atr = isATR ? latestAtrRegime(data, ind.config) : null;
    const accent = isATR
      ? ATR_REGIME_COLORS[atr?.state ?? "unknown"]
      : (colors.accent ?? colors.positive);
    const resolved = isBB ? resolveBollingerParameters(data, ind.config) : null;
    const label = resolved?.fit
      ? `${ind.id.startsWith("bb-b-") ? "%B" : "BB"} (${resolved.period}, ${resolved.stdDev}σ) · ${resolved.fit.best ? "FIT" : "FIT N/A · MANUAL"}`
      : isATR
        ? `${ind.name} · ${ATR_STATE_LABEL[atr?.state ?? "unknown"]}`
        : ind.name;
    const colorKey = colorKeyFor(ind);
    const keyText = colorKey.map((k) => `■ ${k.label}`).join("\n");
    const hidden = hiddenIds.has(ind.id);
    return (
      <div key={ind.id} className={chipsElsewhere ? "flex flex-col items-end gap-0.5" : "contents"}>
        <div className="flex items-center" style={hidden ? { opacity: 0.45 } : undefined}>
          {onToggleHidden && (
            <button
              type="button"
              onClick={() => onToggleHidden(ind.id)}
              className="flex items-center px-0.5 py-0.5 hover:opacity-70"
              style={{ color: hidden ? colors.textSecondary : accent }}
              aria-pressed={hidden}
              aria-label={hidden ? `Show ${ind.name}` : `Hide ${ind.name}`}
              title={
                hidden ? `Show ${ind.name} (still set up)` : `Hide ${ind.name} — keeps its settings`
              }
            >
              {hidden ? <EyeOff className="h-2.5 w-2.5" /> : <Eye className="h-2.5 w-2.5" />}
            </button>
          )}
          {/* Only the × removes — the name is a label. A click that lands on the
              chip by accident (it sits over the chart) must not take it off. */}
          <div
            className="flex items-center gap-1 px-1.5 py-0.5 text-[8px] font-mono font-normal border"
            style={{
              borderColor: `${accent}44`,
              backgroundColor: `${accent}11`,
              color: accent,
            }}
            title={keyText && !chipsElsewhere ? `${ind.name}\n\nColours:\n${keyText}` : ind.name}
          >
            <span>{label}</span>
            <button
              type="button"
              onClick={() => onRemove(ind.id)}
              className="flex items-center hover:opacity-70"
              aria-label={`Remove ${ind.name}`}
              title={`Remove ${ind.name}`}
            >
              <X className="h-2.5 w-2.5" />
            </button>
          </div>
          {editableEntry(ind) && (
            <button
              type="button"
              onClick={() => openIndicatorSettings(ind)}
              className="text-[8px] font-mono px-1 py-0.5 border hover:opacity-70"
              style={{ borderColor: colors.border, color: colors.textSecondary }}
              aria-label={`Settings for ${ind.name}`}
              title={
                isATR
                  ? "ATR settings · color definition"
                  : isBB
                    ? "Bollinger settings · Manual / Fit"
                    : `${ind.name} settings`
              }
            >
              ⚙
            </button>
          )}
        </div>
        {chipsElsewhere && colorKey.length > 0 && !hidden && (
          <ColorKey items={colorKey} muted={colors.textSecondary} />
        )}
      </div>
    );
  };

  /**
   * Every line of one MA as one chip: eye = hide/show them all, each period
   * (in its line's colour) hides/shows that line alone, ⚙ = the lines editor,
   * × = take them all off. × is its own button here — one stray click on a
   * chip holding five lines should not remove five lines.
   */
  const renderMaGroup = (item: Extract<ChipItem, { kind: "ma" }>) => {
    const name = item.entryId.toUpperCase();
    const ids = item.members.map((m) => m.id);
    const allHidden = ids.every((id) => hiddenIds.has(id));
    const accent = colors.accent ?? colors.positive;
    const periodOf = (m: ChartIndicator) =>
      String(
        (m.config.inputParams as Record<string, unknown> | undefined)?.period ?? m.config.period
      );
    return (
      <div
        key={`ma-group-${item.entryId}`}
        className={chipsElsewhere ? "flex flex-col items-end gap-0.5" : "contents"}
      >
        <div className="flex items-center" style={allHidden ? { opacity: 0.45 } : undefined}>
          {onToggleHidden && (
            <button
              type="button"
              onClick={() => {
                // Any line on screen → hide the ones on screen; all hidden → show all.
                for (const id of ids) if (allHidden || !hiddenIds.has(id)) onToggleHidden(id);
              }}
              className="flex items-center px-0.5 py-0.5 hover:opacity-70"
              style={{ color: allHidden ? colors.textSecondary : accent }}
              aria-pressed={allHidden}
              aria-label={allHidden ? `Show all ${name}` : `Hide all ${name}`}
              title={
                allHidden
                  ? `Show every ${name} line`
                  : `Hide every ${name} line — keeps them set up`
              }
            >
              {allHidden ? <EyeOff className="h-2.5 w-2.5" /> : <Eye className="h-2.5 w-2.5" />}
            </button>
          )}
          <div
            className="flex items-center gap-1 px-1.5 py-0.5 text-[8px] font-mono border"
            style={{ borderColor: `${accent}44`, backgroundColor: `${accent}11`, color: accent }}
          >
            <span>{name}</span>
            {item.members.map((m) => {
              const hidden = hiddenIds.has(m.id);
              const lineColor = String(m.config.color ?? accent);
              return onToggleHidden ? (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => onToggleHidden(m.id)}
                  className="hover:opacity-70"
                  style={{
                    color: hidden ? colors.textSecondary : lineColor,
                    textDecoration: hidden ? "line-through" : undefined,
                  }}
                  aria-pressed={!hidden}
                  aria-label={hidden ? `Show ${m.name}` : `Hide ${m.name}`}
                  title={hidden ? `Show ${m.name}` : `Hide ${m.name}`}
                >
                  {periodOf(m)}
                </button>
              ) : (
                <span key={m.id} style={{ color: lineColor }}>
                  {periodOf(m)}
                </span>
              );
            })}
            <button
              type="button"
              onClick={() => {
                for (const id of ids) onRemove(id);
              }}
              className="hover:opacity-70"
              aria-label={`Remove all ${name}`}
              title={`Remove every ${name} line`}
            >
              <X className="h-2.5 w-2.5" />
            </button>
          </div>
          <button
            type="button"
            onClick={() => openIndicatorSettings(item.members[0])}
            className="text-[8px] font-mono px-1 py-0.5 border hover:opacity-70"
            style={{ borderColor: colors.border, color: colors.textSecondary }}
            aria-label={`Settings for ${name} lines`}
            title={`${name} lines — add, remove, period, colour`}
          >
            ⚙
          </button>
        </div>
      </div>
    );
  };

  const chips = groupChipItems(activeIndicators).map((item) =>
    item.kind === "single" ? renderChip(item.ind) : renderMaGroup(item)
  );

  return (
    <div
      className={`flex items-center gap-1 ${
        chipsElsewhere ? "shrink-0" : compact ? "min-w-0 flex-1" : "flex-wrap"
      }`}
      ref={dropdownRef}
    >
      {chipsElsewhere ? (
        chipsTarget && createPortal(chips, chipsTarget)
      ) : (
        <div
          className={
            compact
              ? "flex min-w-0 items-center gap-1 overflow-x-auto whitespace-nowrap [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
              : "contents"
          }
        >
          {chips}
        </div>
      )}

      {onSetAllHidden && activeIndicators.length >= 2 && (
        <AllEye
          allHidden={activeIndicators.every((i) => hiddenIds.has(i.id))}
          onSet={onSetAllHidden}
          on={colors.accent ?? colors.positive}
          off={colors.textSecondary}
        />
      )}

      <div className="relative shrink-0">
        <button
          ref={triggerRef}
          type="button"
          onClick={() => {
            setIsOpen(!isOpen);
            setQuery("");
            setCategoryFilter(null);
            setExpandedId(null);
            setEditing(null);
          }}
          className="flex items-center gap-0.5 px-1.5 py-0.5 text-[8px] font-mono border transition-colors hover:opacity-70"
          style={{
            borderColor: colors.border,
            color: colors.textSecondary,
            backgroundColor: isOpen ? `${colors.accent ?? colors.positive}11` : "transparent",
          }}
          title="Add indicator"
        >
          <Plus className="h-3 w-3" />
          <span>INDICATOR</span>
          <ChevronDown className="h-2.5 w-2.5" />
        </button>

        {isOpen &&
          createPortal(
            <div
              ref={menuRef}
              className="fixed z-50 border min-w-[240px] max-h-[400px] overflow-y-auto"
              style={{
                left: menuPos.left,
                top: menuPos.top,
                backgroundColor: colors.surface,
                borderColor: colors.border,
              }}
            >
              {/* Filter header — sticky so it stays reachable while the list scrolls */}
              <div
                className="sticky top-0 z-10 border-b px-2 py-1.5 flex flex-col gap-1"
                style={{ backgroundColor: colors.surface, borderColor: colors.border }}
              >
                <div className="flex items-center gap-1">
                  <Search
                    className="h-2.5 w-2.5 shrink-0"
                    style={{ color: colors.textSecondary }}
                  />
                  <input
                    ref={searchRef}
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") {
                        e.stopPropagation();
                        if (query) setQuery("");
                        else setIsOpen(false);
                      }
                      // Enter adds the only remaining match — the fast path for
                      // "type three letters, hit enter".
                      if (e.key === "Enter" && matches.length === 1) {
                        handleAdd(matches[0]);
                      }
                    }}
                    placeholder="FILTER"
                    className="flex-1 min-w-0 bg-transparent outline-none text-[9px] font-mono uppercase"
                    style={{ color: colors.text }}
                  />
                  {query && (
                    <button
                      type="button"
                      onClick={() => setQuery("")}
                      className="shrink-0 hover:opacity-70"
                      title="Clear filter"
                    >
                      <X className="h-2.5 w-2.5" style={{ color: colors.textSecondary }} />
                    </button>
                  )}
                </div>
                <div className="flex items-center gap-1 flex-wrap">
                  {categories.map((cat) => {
                    const on = categoryFilter === cat;
                    return (
                      <button
                        key={cat}
                        type="button"
                        onClick={() => setCategoryFilter(on ? null : cat)}
                        className="px-1 py-0 text-[8px] font-mono border transition-colors hover:opacity-70"
                        style={{
                          borderColor: on ? (colors.accent ?? colors.positive) : colors.border,
                          color: on ? (colors.accent ?? colors.positive) : colors.textSecondary,
                          backgroundColor: on
                            ? `${colors.accent ?? colors.positive}15`
                            : "transparent",
                        }}
                      >
                        {CATEGORY_LABELS[cat] ?? cat}
                      </button>
                    );
                  })}
                </div>
              </div>

              {grouped.length === 0 && (
                <div
                  className="px-3 py-2 text-[9px] font-mono"
                  style={{ color: colors.textSecondary }}
                >
                  NO MATCH
                </div>
              )}

              {onToggleWindowUnit && (
                <button
                  type="button"
                  onClick={onToggleWindowUnit}
                  className="w-full flex items-center justify-between px-3 py-1.5 text-[9px] font-mono border-b transition-colors hover:opacity-70"
                  style={{
                    borderColor: colors.border,
                    color: colors.textSecondary,
                    backgroundColor: `${colors.surface}cc`,
                  }}
                  title={
                    windowUnit === "days"
                      ? "Windows are entered in days and converted to bars for the current interval — comparable across timeframes"
                      : "Windows are entered in raw bars — the span they cover changes with the timeframe"
                  }
                >
                  <span className="opacity-60">WINDOW UNIT</span>
                  <span
                    className="font-bold"
                    style={{
                      color: windowUnit === "days" ? colors.positive : colors.textSecondary,
                    }}
                  >
                    {windowUnit === "days" ? "DAYS" : "BARS"}
                  </span>
                </button>
              )}
              {grouped.map(({ category, label, items }) => (
                <div key={category}>
                  <div
                    className="px-3 py-1.5 text-[9px] font-bold tracking-widest uppercase border-b"
                    style={{
                      color: colors.textSecondary,
                      borderColor: colors.border,
                      backgroundColor: `${colors.border}44`,
                    }}
                  >
                    {label}
                  </div>
                  {items.map((entry) => {
                    const isActive = activeIndicators.some((a) => entryIdOf(a) === entry.id);
                    const isExpanded = expandedId === entry.id;
                    const isEditing = isExpanded && editing?.entryId === entry.id;
                    const hasParams = entry.defaultParams.length > 0;
                    const params = getParams(entry);

                    return (
                      <div key={entry.id}>
                        <button
                          type="button"
                          onClick={() => handleAdd(entry)}
                          className="w-full text-left px-3 py-1.5 text-[10px] font-mono flex items-center justify-between border-b transition-colors hover:opacity-70"
                          style={{
                            borderColor: `${colors.border}44`,
                            color: isActive ? (colors.accent ?? colors.positive) : colors.text,
                            backgroundColor: isExpanded
                              ? `${colors.accent ?? colors.positive}14`
                              : isActive
                                ? `${colors.accent ?? colors.positive}08`
                                : "transparent",
                          }}
                        >
                          <div className="flex items-center gap-1">
                            {hasParams ? (
                              isExpanded ? (
                                <ChevronDown className="h-2.5 w-2.5 opacity-60" />
                              ) : (
                                <ChevronRight className="h-2.5 w-2.5 opacity-40" />
                              )
                            ) : (
                              <span className="w-2.5" />
                            )}
                            <span className="font-bold">{entry.name}</span>
                            <span className="opacity-40 text-[8px]">
                              {entry.type === "overlay" ? "overlay" : "pane"}
                            </span>
                          </div>
                          {isActive && !isExpanded && (
                            <span className="text-[8px] opacity-50">ACTIVE</span>
                          )}
                          {isEditing && <span className="text-[8px] opacity-60">EDIT</span>}
                          {isExpanded && <Check className="h-3 w-3 opacity-70" />}
                        </button>

                        {/* Inline param editor */}
                        {isExpanded && (
                          <div
                            className="px-3 py-2 border-b flex flex-col gap-1.5"
                            style={{
                              borderColor: `${colors.border}44`,
                              backgroundColor: `${colors.surface}cc`,
                            }}
                          >
                            {isMaEntry(entry.id) && (
                              <MaLinesEditor
                                entryId={entry.id}
                                current={maInstancesOf(activeIndicators, entry.id)}
                                colors={colors}
                                daysUnit={windowUnit === "days"}
                                onAdd={(params) => onAdd(entry, params)}
                                onRemove={onRemove}
                                onDone={() => {
                                  setExpandedId(null);
                                  setEditing(null);
                                }}
                              />
                            )}
                            {!isMaEntry(entry.id) &&
                              entry.defaultParams.map((p) => {
                                // Only duration params follow the unit switch; std devs,
                                // thresholds and ratios stay unitless.
                                const scaled =
                                  windowUnit === "days" &&
                                  (entry.timeScalableParams?.includes(p.key) ?? false);
                                const controlId = `ind-param-${entry.id}-${p.key}`;
                                return (
                                  <label
                                    key={p.key}
                                    htmlFor={controlId}
                                    className="flex items-center justify-between gap-2"
                                  >
                                    <span className="text-[9px] font-mono opacity-60 min-w-[60px]">
                                      {p.label}
                                      {isBollingerEntry(entry.id) &&
                                        ["period", "stdDev"].includes(p.key) &&
                                        params.fitMode === "sharpe" &&
                                        " (manual)"}
                                      {scaled && (
                                        <span style={{ color: colors.positive }}> (d)</span>
                                      )}
                                    </span>
                                    {p.type === "select" ? (
                                      <select
                                        id={controlId}
                                        value={params[p.key] as string}
                                        onChange={(e) => setParam(entry.id, p.key, e.target.value)}
                                        className="text-right text-[9px] font-mono px-1 py-0.5 border outline-none"
                                        style={{
                                          borderColor: colors.border,
                                          color: colors.text,
                                          backgroundColor: colors.surface,
                                        }}
                                      >
                                        {(p.options ?? []).map((o) => (
                                          <option key={o.value} value={o.value}>
                                            {o.label}
                                          </option>
                                        ))}
                                      </select>
                                    ) : p.type === "color" ? (
                                      <span className="flex items-center gap-1">
                                        <span
                                          className="text-[9px] font-mono opacity-60"
                                          aria-hidden="true"
                                        >
                                          {String(params[p.key] ?? p.default)}
                                        </span>
                                        <input
                                          id={controlId}
                                          type="color"
                                          value={String(params[p.key] ?? p.default)}
                                          onChange={(e) =>
                                            setParam(entry.id, p.key, e.target.value)
                                          }
                                          className="h-4 w-6 cursor-pointer border-0 bg-transparent p-0"
                                        />
                                      </span>
                                    ) : (
                                      <input
                                        id={controlId}
                                        type="number"
                                        value={params[p.key] as number}
                                        min={p.min}
                                        max={p.max}
                                        step={p.step ?? 1}
                                        onChange={(e) =>
                                          setParam(
                                            entry.id,
                                            p.key,
                                            hasSettings(entry.id) && e.target.value === ""
                                              ? ""
                                              : Number.parseFloat(e.target.value)
                                          )
                                        }
                                        className="w-16 text-right text-[9px] font-mono px-1 py-0.5 border bg-transparent outline-none"
                                        style={{ borderColor: colors.border, color: colors.text }}
                                      />
                                    )}
                                  </label>
                                );
                              })}
                            {isBollingerEntry(entry.id) && !validBollingerParams(params) && (
                              <p
                                role="alert"
                                className="text-[9px] font-mono"
                                style={{ color: colors.negative }}
                              >
                                Use a whole period 5–200, deviation 0.5–4 and cost 0–100 bps.
                              </p>
                            )}
                            {isBollingerEntry(entry.id) &&
                              params.fitMode === "sharpe" &&
                              validBollingerParams(params) && (
                                <BollingerFitSummary
                                  data={data}
                                  costBps={Number(params.fitCostBps)}
                                  colors={colors}
                                />
                              )}
                            {isBollingerEntry(entry.id) && (
                              <button
                                type="button"
                                disabled={!validBollingerParams(params)}
                                onClick={() => handleAdd(entry)}
                                className="text-[9px] font-mono border px-2 py-1 disabled:opacity-40"
                                style={{
                                  color: colors.accent ?? colors.positive,
                                  borderColor: colors.border,
                                }}
                              >
                                {params.fitMode === "sharpe" ? "APPLY FIT" : "APPLY MANUAL"}
                              </button>
                            )}
                            {entry.id === "atr-regime" && (
                              <div className="text-[9px] font-mono flex flex-col gap-1.5 max-w-[300px]">
                                <div style={{ color: ATR_REGIME_COLORS.accumulate }}>
                                  GREEN · ATR% ≤ prior baseline × limit AND close &gt; EMA AND EMA
                                  above its value one slope span ago.
                                </div>
                                <div style={{ color: ATR_REGIME_COLORS.avoid }}>
                                  RED · Accumulation filter not met.
                                </div>
                                <div style={{ color: ATR_REGIME_COLORS.unknown }}>
                                  GRAY · History incomplete or baseline has no range.
                                </div>
                                <div style={{ color: colors.textSecondary }}>
                                  Wilder ATR; ATR% = 100 × ATR / close. Baseline = SMA of prior ATR%
                                  values, excluding the current bar. Thin gray line = low-volatility
                                  threshold.
                                </div>
                                {(() => {
                                  const active = activeIndicators.find(
                                    (ind) => ind.id === "atr-regime"
                                  );
                                  const latest = active
                                    ? latestAtrRegime(data, active.config)
                                    : null;
                                  if (!latest) return null;
                                  return (
                                    <div style={{ color: colors.text }}>
                                      APPLIED · {ATR_STATE_LABEL[latest.state]}
                                      <br />
                                      ATR% {latest.atrPercent?.toFixed(3) ?? "—"} · LIMIT{" "}
                                      {latest.thresholdPercent?.toFixed(3) ?? "—"}%<br />
                                      TREND{" "}
                                      {latest.uptrend == null
                                        ? "—"
                                        : latest.uptrend
                                          ? "UP"
                                          : "NOT UP"}
                                    </div>
                                  );
                                })()}
                                <div style={{ color: colors.textSecondary }}>
                                  A configurable volatility/trend filter; low ATR alone does not
                                  prove accumulation. Current-bar color may change until close.
                                </div>
                                {!validAtrInputs(params) && (
                                  <p role="alert" style={{ color: colors.negative }}>
                                    Enter valid periods and an ATR/base limit from 0.1 to 3.
                                  </p>
                                )}
                                <button
                                  type="button"
                                  disabled={!validAtrInputs(params)}
                                  onClick={() => handleAdd(entry)}
                                  className="border px-2 py-1 disabled:opacity-40"
                                  style={{
                                    borderColor: colors.border,
                                    color: colors.accent ?? colors.positive,
                                  }}
                                >
                                  APPLY ATR
                                </button>
                              </div>
                            )}
                            {!hasSettings(entry.id) && !isMaEntry(entry.id) && (
                              <button
                                type="button"
                                onClick={() => handleAdd(entry)}
                                className="text-[9px] font-mono border px-2 py-1"
                                style={{
                                  color: colors.accent ?? colors.positive,
                                  borderColor: colors.border,
                                }}
                              >
                                {isEditing ? "APPLY" : "ADD"}
                              </button>
                            )}
                            <p className="text-[8px] opacity-40 font-mono mt-0.5">
                              {isMaEntry(entry.id)
                                ? "one line per row · same period = same line"
                                : isEditing
                                  ? "applies to the indicator on the chart"
                                  : "click name again to confirm"}
                            </p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>,
            dropdownRef.current?.ownerDocument.body ?? document.body
          )}
      </div>
    </div>
  );
}
