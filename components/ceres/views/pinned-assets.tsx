"use client";

import { type StockQuote as Quote, quoteQueryOptions } from "@/lib/market-data-client";
import { useQueryClient } from "@tanstack/react-query";
import { useAtom, useAtomValue, useSetAtom } from "jotai";
import {
  AlertTriangle,
  Check,
  Edit3,
  Layers,
  Loader2,
  Pin,
  Plus,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { SymbolContextMenu } from "../alerts/SymbolContextMenu";
import { WatchlistAlertsBadge } from "../alerts/WatchlistAlertsBadge";
import {
  type PinGroup,
  type PinTag,
  type PinnedAsset,
  currentViewAtom,
  isDarkModeAtom,
  pinGroupsAtom,
  pinTagsAtom,
  pinnedAssetsAtom,
  stockSearchSymbolAtom,
} from "../atoms";
import { openChartWindowAtom } from "../atoms/chart-windows";
import { extendedSessionMove, sessionConfig, staleMoveStyle } from "../core/market-session";
import { useVisibleSymbols } from "../hooks/useVisibleSymbols";
import { useWatchlistQuotes } from "../hooks/useWatchlistData";
import { useWatchlistSignals } from "../hooks/useWatchlistSignals";
import { ceresColors } from "../lib/theme-config";

type ThemeColors = typeof ceresColors.dark;

// ── Constants ─────────────────────────────────────────────────────────────────

const LS_GROUPS = "bloomberg_pin_groups";
const LS_PINS = "bloomberg_pinned_assets";
const LS_TAGS = "bloomberg_pin_tags";
const LS_PIN_ORDER = "bloomberg_pin_order";
const LS_SORT_KEY = "bloomberg_pin_sort_key";
const LS_SORT_DIR = "bloomberg_pin_sort_dir";
/** Columns whose first click sorts high → low (volume: most traded on top). */
const DESC_FIRST_SORTS = new Set(["volume", "score", "pctChange", "price"]);
const SORT_KEYS = new Set(["symbol", ...DESC_FIRST_SORTS]);
const LS_FOLDED_GROUPS = "bloomberg_watchlist_folded_groups";

const PALETTE = [
  { label: "Gold", hex: "#f59e0b" },
  { label: "Green", hex: "#22c55e" },
  { label: "Blue", hex: "#3b82f6" },
  { label: "Purple", hex: "#a855f7" },
  { label: "Orange", hex: "#f97316" },
  { label: "Red", hex: "#ef4444" },
  { label: "Teal", hex: "#14b8a6" },
  { label: "Slate", hex: "#94a3b8" },
];

import { fmtPriceStd } from "../lib/number-format";
import { displaySymbol } from "../lib/symbol-display";
import { TICK_HEAD, TICK_REGION, TICK_TABLE } from "../lib/tick-grammar";
import {
  DEFAULT_WATCHLIST_GROUP as DEFAULT_GROUP,
  type PinExtras,
  type PinTarget,
  markPinsHydrated,
  pinErrorAtom,
  usePinActions,
} from "../pins/usePinActions";

// ── Types ─────────────────────────────────────────────────────────────────────

// ── Helpers ───────────────────────────────────────────────────────────────────

const fmtPrice = fmtPriceStd;

function fmtPct(n: number) {
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function fmtVol(n: number | null | undefined): string {
  if (n == null) return "—";
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(0)}K`;
  return n.toFixed(0);
}

// ── Order persistence ────────────────────────────────────────────────────────

function saveOrder(pins: PinnedAsset[]) {
  try {
    localStorage.setItem(LS_PIN_ORDER, JSON.stringify(pins.map((p) => p.id)));
    localStorage.setItem(LS_SORT_KEY, "manual");
  } catch {}
}

function applySavedOrder(pins: PinnedAsset[]): PinnedAsset[] {
  try {
    const raw = localStorage.getItem(LS_PIN_ORDER);
    if (!raw) return pins;
    const order: string[] = JSON.parse(raw);
    const orderMap = new Map(order.map((id, idx) => [id, idx]));
    return [...pins].sort((a, b) => {
      const ia = orderMap.get(a.id) ?? Number.POSITIVE_INFINITY;
      const ib = orderMap.get(b.id) ?? Number.POSITIVE_INFINITY;
      return ia - ib;
    });
  } catch {
    return pins;
  }
}

// ── API helpers ───────────────────────────────────────────────────────────────

async function apiGet(path: string) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error(`${r.status}`);
  return r.json();
}

async function apiPost(path: string, body: unknown) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`${r.status}`);
  return r.json();
}

async function apiPatch(path: string, body: unknown) {
  const r = await fetch(path, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`${r.status}`);
  return r.json();
}

async function apiDelete(path: string) {
  const r = await fetch(path, { method: "DELETE" });
  if (!r.ok) throw new Error(`${r.status}`);
  return r.json();
}

// ── ColorPicker ───────────────────────────────────────────────────────────────

function ColorPicker({ value, onChange }: { value: string; onChange: (hex: string) => void }) {
  return (
    <div className="flex gap-1 flex-wrap">
      {PALETTE.map(({ hex, label }) => (
        <button
          aria-pressed={value === hex}
          type="button"
          key={hex}
          data-frame
          title={label}
          onClick={() => onChange(hex)}
          className="w-4 h-4 border-2 transition-all"
          style={{
            background: hex,
            borderColor: value === hex ? "#fff" : "transparent",
            transform: value === hex ? "scale(1.15)" : "scale(1)",
          }}
        />
      ))}
    </div>
  );
}

// ── PriorityStars ─────────────────────────────────────────────────────────────

function PriorityStars({
  value = 1,
  onChange,
  readonly = false,
}: {
  value?: number;
  onChange?: (v: number) => void;
  readonly?: boolean;
}) {
  return (
    <span className="flex gap-0">
      {[1, 2, 3].map((star) => (
        <button
          type="button"
          key={star}
          className={`text-[10px] ${readonly ? "cursor-default" : "hover:opacity-80"}`}
          style={{ color: star <= value ? "#f59e0b" : "#333" }}
          onClick={readonly ? undefined : () => onChange?.(star)}
        >
          *
        </button>
      ))}
    </span>
  );
}

// ── TagChip ───────────────────────────────────────────────────────────────────

function TagChip({ tag }: { tag: PinTag }) {
  return (
    <span
      className="text-[8px] px-1 py-0 font-bold uppercase tracking-wider"
      style={{ background: `${tag.color}22`, color: tag.color, border: `1px solid ${tag.color}44` }}
    >
      {tag.name}
    </span>
  );
}

/**
 * Pins a manager panel under its trigger with `position: fixed`, clamped to the
 * viewport. As an `absolute` child it was clipped by the watchlist column's
 * `overflow: hidden` and, right-aligned to a button near the left edge, opened
 * off-screen — the name field, colours and CREATE were cut off.
 */
function useViewportAnchoredPanel(width: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  useLayoutEffect(() => {
    const anchor = ref.current?.parentElement?.getBoundingClientRect();
    if (!anchor) return;
    const maxLeft = window.innerWidth - width - 4;
    setPos({ left: Math.max(4, Math.min(anchor.left, maxLeft)), top: anchor.bottom + 2 });
  }, [width]);
  return {
    ref,
    /** Positioned and visible — only now can the panel's input take focus. */
    ready: pos != null,
    style: pos
      ? { position: "fixed" as const, left: pos.left, top: pos.top, width }
      : { position: "fixed" as const, visibility: "hidden" as const, width },
  };
}

// ── GroupManagerPanel ─────────────────────────────────────────────────────────

/** One row of the group list: shows the group, switches to an inline editor on
 *  click. Rename and recolour both go through the same `onRename` patch. */
function GroupRow({
  group,
  count,
  colors,
  canDelete,
  onRename,
  onDelete,
}: {
  group: PinGroup;
  count: number;
  colors: ThemeColors;
  canDelete: boolean;
  onRename: (id: string, patch: { name?: string; color?: string }) => void;
  onDelete: (id: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(group.name);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (editing) inputRef.current?.select();
  }, [editing]);

  const commit = () => {
    const n = name.trim();
    setEditing(false);
    if (!n || n === group.name) {
      setName(group.name);
      return;
    }
    onRename(group.id, { name: n });
  };

  if (editing) {
    return (
      <div className="space-y-1 py-0.5">
        <div className="flex items-center gap-1">
          <input
            ref={inputRef}
            className="text-[10px] px-1 py-0.5 border outline-none font-mono flex-1 min-w-0"
            style={{
              background: colors.background,
              color: colors.text,
              borderColor: colors.accent,
            }}
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") commit();
              if (e.key === "Escape") {
                setName(group.name);
                setEditing(false);
              }
            }}
          />
          <button type="button" title="Save" onClick={commit}>
            <Check className="h-3 w-3" style={{ color: colors.accent }} />
          </button>
          <button
            type="button"
            title="Cancel"
            onClick={() => {
              setName(group.name);
              setEditing(false);
            }}
          >
            <X className="h-3 w-3" style={{ color: colors.textSecondary }} />
          </button>
        </div>
        <ColorPicker value={group.color} onChange={(hex) => onRename(group.id, { color: hex })} />
      </div>
    );
  }

  return (
    <div className="flex items-center gap-1 py-0.5 group/row">
      <span className="w-2 h-2 shrink-0" style={{ background: group.color }} title={group.color} />
      <button
        type="button"
        title="Rename group"
        className="flex-1 min-w-0 text-left text-[10px] font-mono truncate hover:underline"
        style={{ color: colors.text }}
        onClick={() => setEditing(true)}
      >
        {group.name}
      </button>
      <span className="text-[9px] shrink-0" style={{ color: colors.textSecondary }}>
        {count}
      </span>
      <button type="button" title="Rename group" onClick={() => setEditing(true)}>
        <Edit3 className="h-2.5 w-2.5" style={{ color: colors.textSecondary }} />
      </button>
      <button
        type="button"
        title={
          canDelete ? "Delete group (pins move to the first group)" : "Cannot delete the last group"
        }
        disabled={!canDelete}
        className="disabled:opacity-25"
        onClick={() => canDelete && onDelete(group.id)}
      >
        <Trash2 className="h-2.5 w-2.5 text-red-400 hover:opacity-70" />
      </button>
    </div>
  );
}

function GroupManagerPanel({
  groups,
  pins,
  colors,
  onCreateGroup,
  onRenameGroup,
  onDeleteGroup,
  onClose,
}: {
  groups: PinGroup[];
  pins: PinnedAsset[];
  colors: ThemeColors;
  onCreateGroup: (g: PinGroup) => void;
  onRenameGroup: (id: string, patch: { name?: string; color?: string }) => void;
  onDeleteGroup: (id: string) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState("");
  const [color, setColor] = useState(PALETTE[0].hex);
  const inputRef = useRef<HTMLInputElement>(null);
  const panel = useViewportAnchoredPanel(224);
  useEffect(() => {
    if (panel.ready) inputRef.current?.focus();
  }, [panel.ready]);

  const counts = useMemo(() => {
    const m: Record<string, number> = {};
    for (const p of pins) m[p.groupId] = (m[p.groupId] ?? 0) + 1;
    return m;
  }, [pins]);

  const submit = () => {
    const n = name.trim();
    if (!n) return;
    onCreateGroup({ id: Date.now().toString(), name: n, color });
    setName("");
  };

  return (
    <div
      ref={panel.ref}
      className="z-50 border p-2 text-xs space-y-1.5"
      style={{ ...panel.style, background: colors.surface, borderColor: colors.border }}
    >
      <div className="flex items-center justify-between">
        <span className="font-bold tracking-widest text-[9px]" style={{ color: colors.accent }}>
          GROUP MANAGER
        </span>
        <button type="button" onClick={onClose}>
          <X className="h-3 w-3" style={{ color: colors.textSecondary }} />
        </button>
      </div>
      <div className="space-y-0.5 max-h-40 overflow-y-auto">
        {groups.length === 0 && (
          <div
            className="text-center py-1 opacity-50 text-[9px]"
            style={{ color: colors.textSecondary }}
          >
            No groups
          </div>
        )}
        {groups.map((g) => (
          <GroupRow
            key={g.id}
            group={g}
            count={counts[g.id] ?? 0}
            colors={colors}
            canDelete={groups.length > 1}
            onRename={onRenameGroup}
            onDelete={onDeleteGroup}
          />
        ))}
      </div>
      <div className="border-t pt-1.5" style={{ borderColor: colors.border }}>
        <input
          ref={inputRef}
          className="text-[10px] px-1 py-0.5 border outline-none font-mono w-full mb-1"
          style={{ background: colors.background, color: colors.text, borderColor: colors.border }}
          placeholder="Group name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") submit();
            if (e.key === "Escape") onClose();
          }}
        />
        <ColorPicker value={color} onChange={setColor} />
        <button
          type="button"
          className="mt-1 text-[10px] px-2 py-0.5 font-bold w-full disabled:opacity-40"
          style={{ background: colors.accent, color: "#000" }}
          disabled={!name.trim()}
          onClick={submit}
        >
          CREATE
        </button>
      </div>
    </div>
  );
}

// ── TagManagerPanel ───────────────────────────────────────────────────────────

function TagManagerPanel({
  tags,
  colors,
  onCreateTag,
  onDeleteTag,
  onClose,
}: {
  tags: PinTag[];
  colors: typeof ceresColors.dark;
  onCreateTag: (t: PinTag) => void;
  onDeleteTag: (id: string) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState("");
  const [color, setColor] = useState(PALETTE[7].hex);
  const inputRef = useRef<HTMLInputElement>(null);
  const panel = useViewportAnchoredPanel(224);
  useEffect(() => {
    if (panel.ready) inputRef.current?.focus();
  }, [panel.ready]);

  const submit = () => {
    const n = name.trim();
    if (!n) return;
    onCreateTag({ id: Date.now().toString(), name: n, color });
    setName("");
  };

  return (
    <div
      ref={panel.ref}
      className="z-50 border p-2 text-xs space-y-1.5"
      style={{ ...panel.style, background: colors.surface, borderColor: colors.border }}
    >
      <div className="flex items-center justify-between">
        <span className="font-bold tracking-widest text-[9px]" style={{ color: colors.accent }}>
          TAG MANAGER
        </span>
        <button type="button" onClick={onClose}>
          <X className="h-3 w-3" style={{ color: colors.textSecondary }} />
        </button>
      </div>
      <div className="space-y-0.5 max-h-32 overflow-y-auto">
        {tags.length === 0 && (
          <div
            className="text-center py-1 opacity-50 text-[9px]"
            style={{ color: colors.textSecondary }}
          >
            No tags
          </div>
        )}
        {tags.map((t) => (
          <div key={t.id} className="flex items-center justify-between">
            <TagChip tag={t} />
            <button type="button" onClick={() => onDeleteTag(t.id)}>
              <Trash2 className="h-2.5 w-2.5 text-red-400 hover:opacity-70" />
            </button>
          </div>
        ))}
      </div>
      <div className="border-t pt-1.5" style={{ borderColor: colors.border }}>
        <input
          ref={inputRef}
          className="text-[10px] px-1 py-0.5 border outline-none font-mono w-full mb-1"
          style={{ background: colors.background, color: colors.text, borderColor: colors.border }}
          placeholder="Tag name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") submit();
            if (e.key === "Escape") onClose();
          }}
        />
        <ColorPicker value={color} onChange={setColor} />
        <button
          type="button"
          className="mt-1 text-[10px] px-2 py-0.5 font-bold w-full disabled:opacity-40"
          style={{ background: colors.accent, color: "#000" }}
          disabled={!name.trim()}
          onClick={submit}
        >
          CREATE
        </button>
      </div>
    </div>
  );
}

// ── AddCardForm ───────────────────────────────────────────────────────────────

const NEW_GROUP = "__new__";

function AddCardForm({
  groupId,
  groups,
  colors,
  onAdd,
  onCancel,
}: {
  groupId: string;
  groups: PinGroup[];
  colors: typeof ceresColors.dark;
  onAdd: (symbol: string, target: PinTarget, extras: PinExtras) => void;
  onCancel: () => void;
}) {
  const [symbol, setSymbol] = useState("");
  const [newGroupName, setNewGroupName] = useState("");
  const [comment, setComment] = useState("");
  const [buyTarget, setBuyTarget] = useState("");
  const [sellTarget, setSellTarget] = useState("");
  const [selGroup, setSelGroup] = useState(groupId);
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => inputRef.current?.focus(), []);

  const iSt = { background: colors.background, color: colors.text, borderColor: colors.border };

  const creatingGroup = selGroup === NEW_GROUP;
  const canSubmit = !!symbol.trim() && (!creatingGroup || !!newGroupName.trim());

  const submit = () => {
    const sym = symbol.trim().toUpperCase();
    if (!sym || !canSubmit) return;
    // Only send what the user typed: an already-pinned symbol is MOVED here and
    // must keep its own note / targets unless the form overrides them.
    const extras: PinExtras = {};
    if (comment.trim()) extras.comment = comment.trim();
    if (buyTarget) extras.buyTarget = Number.parseFloat(buyTarget);
    if (sellTarget) extras.sellTarget = Number.parseFloat(sellTarget);
    onAdd(
      sym,
      creatingGroup ? { newGroup: { name: newGroupName.trim() } } : { groupId: selGroup },
      extras
    );
  };

  return (
    <div
      className="col-span-3 flex flex-wrap items-center gap-1.5 px-2 py-1.5 border-b"
      style={{ background: `${colors.accent}08`, borderColor: colors.border }}
    >
      <input
        ref={inputRef}
        className="text-[10px] px-1.5 py-0.5 border outline-none font-mono font-bold w-20 uppercase"
        style={iSt}
        placeholder="TICKER"
        value={symbol}
        onChange={(e) => setSymbol(e.target.value.toUpperCase())}
        onKeyDown={(e) => {
          if (e.key === "Enter") submit();
          if (e.key === "Escape") onCancel();
        }}
      />
      <select
        className="text-[9px] px-0.5 py-0.5 border font-mono"
        style={iSt}
        value={selGroup}
        onChange={(e) => setSelGroup(e.target.value)}
      >
        {groups.map((g) => (
          <option key={g.id} value={g.id}>
            {g.name}
          </option>
        ))}
        <option value={NEW_GROUP}>+ New group…</option>
      </select>
      {creatingGroup && (
        <input
          className="text-[10px] px-1.5 py-0.5 border outline-none font-mono w-24"
          style={iSt}
          placeholder="Group name"
          maxLength={40}
          value={newGroupName}
          onChange={(e) => setNewGroupName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") submit();
            if (e.key === "Escape") setSelGroup(groupId);
          }}
        />
      )}
      <input
        className="text-[10px] px-1 py-0.5 border outline-none font-mono w-14"
        style={{ ...iSt, color: "#4ade80" }}
        type="number"
        min="0"
        step="0.01"
        placeholder="Buy $"
        value={buyTarget}
        onChange={(e) => setBuyTarget(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") submit();
          if (e.key === "Escape") onCancel();
        }}
      />
      <input
        className="text-[10px] px-1 py-0.5 border outline-none font-mono w-14"
        style={{ ...iSt, color: "#f87171" }}
        type="number"
        min="0"
        step="0.01"
        placeholder="Sell $"
        value={sellTarget}
        onChange={(e) => setSellTarget(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") submit();
          if (e.key === "Escape") onCancel();
        }}
      />
      <input
        className="text-[10px] px-1 py-0.5 border outline-none font-mono flex-1 min-w-[60px]"
        style={iSt}
        placeholder="Note…"
        value={comment}
        onChange={(e) => setComment(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") submit();
          if (e.key === "Escape") onCancel();
        }}
      />
      <div className="flex gap-1">
        <button
          type="button"
          className="text-[9px] px-2 py-0.5 font-bold flex items-center gap-0.5 disabled:opacity-40"
          style={{ background: colors.accent, color: "#000" }}
          disabled={!canSubmit}
          onClick={submit}
        >
          <Pin className="h-2.5 w-2.5" />
          PIN
        </button>
        <button
          type="button"
          className="text-[9px] px-2 py-0.5"
          style={{ background: colors.border, color: colors.textSecondary }}
          onClick={onCancel}
        >
          ESC
        </button>
      </div>
    </div>
  );
}

// ── EditCardForm ──────────────────────────────────────────────────────────────

function EditCardForm({
  pin,
  groups,
  allTags,
  colors,
  onSave,
  onCancel,
  onDelete,
}: {
  pin: PinnedAsset;
  groups: PinGroup[];
  allTags: PinTag[];
  colors: typeof ceresColors.dark;
  onSave: (id: string, updates: Partial<PinnedAsset>) => void;
  onCancel: () => void;
  onDelete: (id: string) => void;
}) {
  const [editComment, setEditComment] = useState(pin.comment);
  const [editGroupId, setEditGroupId] = useState(pin.groupId);
  const [editBuyTarget, setEditBuyTarget] = useState(pin.buyTarget?.toString() ?? "");
  const [editSellTarget, setEditSellTarget] = useState(pin.sellTarget?.toString() ?? "");
  const [editPriority, setEditPriority] = useState(pin.priority ?? 1);
  const [editTags, setEditTags] = useState<string[]>(pin.tags ?? []);

  const iSt = { background: colors.background, color: colors.text, borderColor: colors.border };

  const save = () => {
    onSave(pin.id, {
      comment: editComment,
      groupId: editGroupId,
      // null, not undefined: handleSaveEdit only sends the fields that are
      // present in the update, so an emptied box used to clear the target in
      // the local list and leave it untouched in the database - the pin came
      // back with its old target on the next load, and the price-target badge
      // started warning again about a target the user had just deleted.
      buyTarget: editBuyTarget ? Number.parseFloat(editBuyTarget) : null,
      sellTarget: editSellTarget ? Number.parseFloat(editSellTarget) : null,
      priority: editPriority,
      tags: editTags,
    });
    onCancel();
  };

  const toggleTag = (tagId: string) =>
    setEditTags((ts) => (ts.includes(tagId) ? ts.filter((t) => t !== tagId) : [...ts, tagId]));

  return (
    <div
      className="col-span-3 flex flex-wrap items-center gap-1.5 px-2 py-1.5 border-b"
      style={{ background: `${colors.accent}0a`, borderColor: colors.border }}
    >
      <span className="font-bold font-mono text-[10px]" style={{ color: colors.accent }}>
        {displaySymbol(pin)}
      </span>
      <PriorityStars value={editPriority} onChange={setEditPriority} />
      {groups.length > 1 && (
        <select
          className="text-[9px] px-0.5 py-0.5 border font-mono"
          style={iSt}
          value={editGroupId}
          onChange={(e) => setEditGroupId(e.target.value)}
        >
          {groups.map((g) => (
            <option key={g.id} value={g.id}>
              {g.name}
            </option>
          ))}
        </select>
      )}
      <input
        className="text-[10px] px-1 py-0.5 border outline-none font-mono w-14"
        style={{ ...iSt, color: "#4ade80" }}
        type="number"
        min="0"
        step="0.01"
        placeholder="Buy $"
        value={editBuyTarget}
        onChange={(e) => setEditBuyTarget(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") save();
          if (e.key === "Escape") onCancel();
        }}
      />
      <input
        className="text-[10px] px-1 py-0.5 border outline-none font-mono w-14"
        style={{ ...iSt, color: "#f87171" }}
        type="number"
        min="0"
        step="0.01"
        placeholder="Sell $"
        value={editSellTarget}
        onChange={(e) => setEditSellTarget(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") save();
          if (e.key === "Escape") onCancel();
        }}
      />
      <input
        className="text-[10px] px-1 py-0.5 border outline-none font-mono flex-1 min-w-[60px]"
        style={iSt}
        placeholder="Note…"
        value={editComment}
        onChange={(e) => setEditComment(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") save();
          if (e.key === "Escape") onCancel();
        }}
      />
      {allTags.length > 0 && (
        <div className="flex flex-wrap gap-0.5">
          {allTags.map((t) => (
            <label key={t.id} className="flex items-center gap-0.5 cursor-pointer">
              <input
                type="checkbox"
                checked={editTags.includes(t.id)}
                onChange={() => toggleTag(t.id)}
                className="w-2 h-2"
              />
              <span className="text-[8px]" style={{ color: t.color }}>
                {t.name}
              </span>
            </label>
          ))}
        </div>
      )}
      <div className="flex gap-1">
        <button
          type="button"
          className="text-[9px] px-1.5 py-0.5 font-bold flex items-center gap-0.5"
          style={{ background: "#22c55e22", color: "#4ade80", border: "1px solid #22c55e44" }}
          onClick={save}
        >
          <Check className="h-2.5 w-2.5" />
          OK
        </button>
        <button
          type="button"
          className="text-[9px] px-1.5 py-0.5"
          style={{ background: colors.border, color: colors.textSecondary }}
          onClick={onCancel}
        >
          ESC
        </button>
        <button
          type="button"
          className="text-[9px] px-1 py-0.5"
          style={{ color: "#f87171" }}
          onClick={() => onDelete(pin.id)}
        >
          <Trash2 className="h-2.5 w-2.5" />
        </button>
      </div>
    </div>
  );
}

// ── Compact (MARKET MONITOR-style) row ─────────────────────────────────────────────
//
// Same grammar as the MKT MARKET MONITOR board: one mono line (lib/tick-grammar), five columns —
// SYM · LAST · CHG · VOL (today's session volume) · SIG. Company name, pin return, targets and comment move
// into the tooltip, so a squeezed panel still shows many rows.

const COMPACT_COLS = 5;
const COMPACT_CELL = "pl-1 pr-0.5 py-0 text-right whitespace-nowrap tabular-nums";

function scoreColor(score: number) {
  return score >= 3
    ? "#22c55e"
    : score >= 1
      ? "#4ade80"
      : score <= -3
        ? "#ef4444"
        : score <= -1
          ? "#f87171"
          : "#888";
}

const CompactWatchRow = memo(function CompactWatchRow({
  pin,
  quote: q,
  score,
  quoteError,
  colors,
  tagNames,
  onOpen,
  onEdit,
  onRemove,
  index,
  isDragging,
  isDragOver,
  onDragStartRow,
  onDragOverRow,
  onDropRow,
  onDragEndRow,
}: {
  pin: PinnedAsset;
  quote: Quote | undefined;
  score: number | undefined;
  quoteError: string | undefined;
  colors: ThemeColors;
  /** the pin's tags, already joined (a string keeps the memo) */
  tagNames: string;
  onOpen: (symbol: string, e?: { shiftKey?: boolean; altKey?: boolean; metaKey?: boolean }) => void;
  onEdit: (id: string) => void;
  onRemove: (id: string) => void;
  /** position in the sorted list — what handleReorder indexes */
  index: number;
  isDragging: boolean;
  isDragOver: boolean;
  onDragStartRow: (index: number) => void;
  onDragOverRow: (index: number) => void;
  onDropRow: (index: number) => void;
  onDragEndRow: () => void;
}) {
  const regPrice = q?.regularMarketPrice;
  const regPct = q?.regularMarketChangePercent;
  // PRE/AH: the extended print takes over LAST/CHG — the regular numbers are
  // frozen at the close then, and two extra columns squeezed SYM to 2 letters.
  // The regular close moves to the tooltip; a P/A mark says which price this is.
  const ext = extendedSessionMove(q);
  const extColor = ext ? sessionConfig(q?.marketState)?.color : undefined;
  const price = ext ? ext.price : regPrice;
  const pct = ext ? ext.pct : regPct;
  const buyAlert = price != null && pin.buyTarget != null && price <= pin.buyTarget;
  const sellAlert = price != null && pin.sellTarget != null && price >= pin.sellTarget;
  const sincePin =
    price != null && pin.priceAtPin != null && pin.priceAtPin > 0
      ? ((price - pin.priceAtPin) / pin.priceAtPin) * 100
      : null;
  // A move from a session that has already ended is dimmed, never read as today's.
  const stale = q && !ext ? staleMoveStyle(q) : null;
  const title = [
    q?.shortName ?? pin.symbol,
    ext
      ? `${ext.label} ${fmtPrice(ext.price)}${ext.pct != null ? ` ${fmtPct(ext.pct)}` : ""} · close ${
          regPrice != null ? fmtPrice(regPrice) : "—"
        }${regPct != null ? ` ${fmtPct(regPct)}` : ""}`
      : null,
    sincePin != null && pin.priceAtPin != null
      ? `since pin ${fmtPct(sincePin)} @${fmtPrice(pin.priceAtPin)}`
      : null,
    pin.buyTarget != null ? `buy ${fmtPrice(pin.buyTarget)}` : null,
    pin.sellTarget != null ? `sell ${fmtPrice(pin.sellTarget)}` : null,
    tagNames ? `tags: ${tagNames}` : null,
    pin.comment || null,
    stale?.title ?? null,
    quoteError ? `price delayed: ${quoteError}` : null,
    "drag to reorder · drag onto a group to move · double-click to edit",
  ]
    .filter(Boolean)
    .join("\n");
  return (
    <SymbolContextMenu
      symbol={pin.symbol}
      colors={colors}
      onOpen={onOpen}
      onRemove={() => onRemove(pin.id)}
    >
      {/* biome-ignore lint/a11y/useKeyWithClickEvents: row click is a shortcut; the symbol opens from the keyboard via the context menu */}
      <tr
        data-wl-sym={pin.symbol}
        className="cursor-pointer hover:bg-[#111]"
        style={{
          borderBottom: "1px solid #111",
          boxShadow: isDragOver ? "inset 0 2px #00FFFF" : undefined,
          opacity: isDragging ? 0.4 : 1,
          background: sellAlert ? "#ef444414" : buyAlert ? "#22c55e14" : undefined,
        }}
        title={title}
        draggable
        onDragStart={(e) => {
          e.dataTransfer.effectAllowed = "move";
          onDragStartRow(index);
        }}
        onDragOver={(e) => {
          e.preventDefault();
          onDragOverRow(index);
        }}
        onDrop={(e) => {
          e.preventDefault();
          onDropRow(index);
        }}
        onDragEnd={onDragEndRow}
        onClick={(e) => onOpen(pin.symbol, e)}
        onDoubleClick={() => onEdit(pin.id)}
      >
        <td
          className="px-1 py-0 text-left font-bold truncate max-w-0 w-full min-w-[5ch]"
          style={{ color: sellAlert ? "#ef4444" : buyAlert ? "#4ade80" : colors.accent }}
        >
          {displaySymbol(pin)}
          {quoteError && <span className="text-amber-400">!</span>}
        </td>
        <td className={COMPACT_CELL} style={{ color: colors.text }}>
          {price != null ? fmtPrice(price) : "—"}
          {ext && (
            <sup className="text-[7px] ml-px font-bold" style={{ color: extColor }}>
              {ext.short.charAt(0)}
            </sup>
          )}
        </td>
        <td
          className={COMPACT_CELL}
          style={{
            color: pct == null ? colors.textSecondary : pct >= 0 ? "#00FF00" : "#FF0000",
            opacity: stale?.opacity,
          }}
        >
          {pct != null ? fmtPct(pct) : "—"}
        </td>
        <td className={COMPACT_CELL} style={{ color: colors.textSecondary }}>
          {q?.regularMarketVolume ? fmtVol(q.regularMarketVolume) : "—"}
        </td>
        <td
          className={`${COMPACT_CELL} font-bold`}
          style={{ color: score == null ? colors.textSecondary : scoreColor(score) }}
        >
          {score == null ? "·" : score > 0 ? `+${score}` : score}
        </td>
      </tr>
    </SymbolContextMenu>
  );
});

/** "3m old" / "2h old" / "1d old" — age of the oldest cached row on the strip. */
function fmtCachedAge(ms: number): string {
  const m = Math.max(0, Math.round(ms / 60_000));
  if (m < 60) return `${m}m old`;
  const h = Math.round(m / 60);
  return h < 48 ? `${h}h old` : `${Math.round(h / 24)}d old`;
}

// ── Main component ────────────────────────────────────────────────────────────

/**
 * Memoised: MKT re-renders on every keystroke / chart state change, and this
 * table (quotes × signals × PM per row) is the most expensive thing in it.
 * Callers must pass a stable `onSymbolClick`.
 */
export const PinnedAssets = memo(function PinnedAssets({
  onSymbolClick,
}: { onSymbolClick?: (symbol: string, e?: { altKey?: boolean; metaKey?: boolean }) => void } = {}) {
  const [isDarkMode] = useAtom(isDarkModeAtom);
  const colors = isDarkMode ? ceresColors.dark : ceresColors.light;

  const [groups, setGroups] = useAtom(pinGroupsAtom);
  const [pins, setPins] = useAtom(pinnedAssetsAtom);
  const [tags, setTags] = useAtom(pinTagsAtom);
  const setCurrentView = useSetAtom(currentViewAtom);
  const setStockSymbol = useSetAtom(stockSearchSymbolAtom);
  const openChartWindow = useSetAtom(openChartWindowAtom);

  const queryClient = useQueryClient();
  const [page, setPage] = useState(0);
  const pageSize = 100;
  const [showGroupMgr, setShowGroupMgr] = useState(false);
  const [showTagMgr, setShowTagMgr] = useState(false);
  /** Last failed group/pin write — shown in the header so an optimistic update
   *  that got rolled back is never silent. */
  const [mutError, setMutError] = useState<string>("");
  const [showAddRow, setShowAddRow] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  // Default: today's volume, most traded first — inside each group, since the
  // compact sections keep the sort order per group.
  const [sortKey, setSortKey] = useState<string>("volume");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const restoreSort = (key: string) => {
    // A key saved by a column that is gone (TABLE's RSI, PM …) keeps the default.
    if (key !== "manual" && !SORT_KEYS.has(key)) return;
    setSortKey(key);
    try {
      const d = localStorage.getItem(LS_SORT_DIR);
      setSortDir(d === "asc" || d === "desc" ? d : DESC_FIRST_SORTS.has(key) ? "desc" : "asc");
    } catch {}
  };
  const [filterGroup, setFilterGroup] = useState<string>("all");

  const [syncStatus, setSyncStatus] = useState<"idle" | "syncing" | "ok" | "error">("idle");
  const [syncError, setSyncError] = useState<string>("");
  const [foldedGroups, setFoldedGroups] = useState<string[]>([]);
  // Restored after mount, not in the initializer: the server renders the
  // default, and a different first client render is a hydration mismatch.
  useEffect(() => {
    try {
      const g = JSON.parse(localStorage.getItem(LS_FOLDED_GROUPS) ?? "[]");
      if (Array.isArray(g)) setFoldedGroups(g.filter((x) => typeof x === "string"));
    } catch {
      /* private mode — keep defaults */
    }
  }, []);
  const toggleGroupFold = (id: string) => {
    setFoldedGroups((prev) => {
      const next = prev.includes(id) ? prev.filter((g) => g !== id) : [...prev, id];
      try {
        localStorage.setItem(LS_FOLDED_GROUPS, JSON.stringify(next));
      } catch {}
      return next;
    });
  };

  // Drag-to-reorder state
  const [dragIdx, setDragIdx] = useState<number | null>(null);
  const [dragOverIdx, setDragOverIdx] = useState<number | null>(null);
  /** group header the dragged row is hovering — the drop target for a group move. */
  const [dragOverGroup, setDragOverGroup] = useState<string | null>(null);

  // ── localStorage helpers ──────────────────────────────────────────────────

  const saveToLS = useCallback((g: PinGroup[], p: PinnedAsset[], t: PinTag[]) => {
    try {
      localStorage.setItem(LS_GROUPS, JSON.stringify(g));
      localStorage.setItem(LS_PINS, JSON.stringify(p));
      localStorage.setItem(LS_TAGS, JSON.stringify(t));
    } catch {
      /* ignore quota errors */
    }
  }, []);

  /** Row as the pins API returns it — snake_case, every field optional. */
  interface PinRow {
    id: string;
    symbol: string;
    group_id: string;
    comment?: string | null;
    added_at?: string | null;
    addedAt?: string | null;
    buy_target?: number | null;
    sell_target?: number | null;
    price_at_pin?: number | null;
    priority?: number | null;
    tags?: string[] | null;
  }

  const mapAsset = (a: PinRow): PinnedAsset => ({
    id: a.id,
    symbol: a.symbol,
    groupId: a.group_id,
    comment: a.comment ?? "",
    addedAt: a.added_at ?? a.addedAt ?? "",
    buyTarget: a.buy_target ?? null,
    sellTarget: a.sell_target ?? null,
    priceAtPin: a.price_at_pin ?? undefined,
    priority: a.priority ?? 1,
    tags: a.tags ?? [],
  });

  // ── Initial load ────────────────────────────────────────────────────────

  const didLoad = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: one-shot bootstrap guarded by didLoad — re-running on every setter identity would refetch the whole watchlist
  useEffect(() => {
    if (didLoad.current) return;
    didLoad.current = true;

    const loadFromDB = async () => {
      setSyncStatus("syncing");
      try {
        const [gRes, aRes, tRes] = await Promise.all([
          apiGet("/api/pins/groups"),
          apiGet("/api/pins/assets"),
          apiGet("/api/pins/tags"),
        ]);

        // Backend returns a plain array; handle both array and wrapped-object shapes
        const rawGroups = Array.isArray(gRes) ? gRes : (gRes.groups ?? []);
        const rawAssets = Array.isArray(aRes) ? aRes : (aRes.assets ?? []);
        const rawTags = Array.isArray(tRes) ? tRes : (tRes.tags ?? []);

        const dbGroups: PinGroup[] = rawGroups.map((g: PinGroup) => ({
          id: g.id,
          name: g.name,
          color: g.color,
        }));
        const dbAssets: PinnedAsset[] = rawAssets.map(mapAsset);
        const dbTags: PinTag[] = rawTags.map((t: PinTag) => ({
          id: t.id,
          name: t.name,
          color: t.color,
        }));

        if (dbGroups.length === 0) {
          const lsGroups = localStorage.getItem(LS_GROUPS);
          const lsPins = localStorage.getItem(LS_PINS);
          if (lsGroups || lsPins) {
            const migrateGroups: PinGroup[] = lsGroups ? JSON.parse(lsGroups) : [DEFAULT_GROUP];
            const migratePins: PinnedAsset[] = lsPins ? JSON.parse(lsPins) : [];
            try {
              await apiPost("/api/pins/import", { groups: migrateGroups, assets: migratePins });
              const [g2, a2] = await Promise.all([
                apiGet("/api/pins/groups"),
                apiGet("/api/pins/assets"),
              ]);
              const rawG2 = Array.isArray(g2) ? g2 : (g2.groups ?? []);
              const rawA2 = Array.isArray(a2) ? a2 : (a2.assets ?? []);
              const migratedGroups = rawG2.map((g: PinGroup) => ({
                id: g.id,
                name: g.name,
                color: g.color,
              }));
              const migratedAssets = rawA2.map(mapAsset);
              if (migratedGroups.length > 0 || migratedAssets.length > 0) {
                const ordered = applySavedOrder(migratedAssets);
                setGroups(migratedGroups.length > 0 ? migratedGroups : [DEFAULT_GROUP]);
                setPins(ordered);
                setTags(dbTags);
                saveToLS(migratedGroups, ordered, dbTags);
                const savedSortKey = localStorage.getItem(LS_SORT_KEY);
                if (savedSortKey) restoreSort(savedSortKey);
                setSyncStatus("ok");
                return;
              }
              // Re-fetch returned empty — fall through to LS fallback below
            } catch {
              /* fall through */
            }
          }
          if (dbGroups.length === 0) {
            const lsGroupsFallback: PinGroup[] = lsGroups ? JSON.parse(lsGroups) : [DEFAULT_GROUP];
            const lsPinsFallback: PinnedAsset[] = lsPins ? JSON.parse(lsPins) : [];
            // The DB is reachable but has no groups, so seed the fallback ones.
            // pinned_assets.group_id is a real FK (PRAGMA foreign_keys = ON), so
            // without this row every "add pin" POST fails and the pin disappears
            // on the next reload.
            try {
              await apiPost("/api/pins/import", { groups: lsGroupsFallback, assets: [] });
            } catch (seedErr) {
              console.warn("[PinnedAssets] default group seed failed", seedErr);
            }
            const ordered = applySavedOrder(lsPinsFallback);
            setGroups(lsGroupsFallback);
            setPins(ordered);
            setTags(dbTags);
            saveToLS(lsGroupsFallback, ordered, dbTags);
            const savedSortKey = localStorage.getItem(LS_SORT_KEY);
            if (savedSortKey) restoreSort(savedSortKey);
            setSyncStatus("ok");
            return;
          }
        }

        const orderedDbAssets = applySavedOrder(dbAssets);
        setGroups(dbGroups.length > 0 ? dbGroups : [DEFAULT_GROUP]);
        setPins(orderedDbAssets);
        setTags(dbTags);
        saveToLS(dbGroups, orderedDbAssets, dbTags);
        const savedSortKey = localStorage.getItem(LS_SORT_KEY);
        if (savedSortKey) restoreSort(savedSortKey);
        setSyncStatus("ok");
      } catch (err) {
        console.warn("[PinnedAssets] Backend unavailable, using localStorage", err);
        setSyncStatus("error");
        setSyncError("DB offline");
        try {
          const lsGroups = localStorage.getItem(LS_GROUPS);
          const lsPins = localStorage.getItem(LS_PINS);
          const lsTags = localStorage.getItem(LS_TAGS);
          const parsed = lsPins ? JSON.parse(lsPins) : [];
          setGroups(lsGroups ? JSON.parse(lsGroups) : [DEFAULT_GROUP]);
          setPins(applySavedOrder(parsed));
          setTags(lsTags ? JSON.parse(lsTags) : []);
          const savedSortKey = localStorage.getItem(LS_SORT_KEY);
          if (savedSortKey) restoreSort(savedSortKey);
        } catch {
          setGroups([DEFAULT_GROUP]);
        }
      }
    };

    // Paint the last known list at once. Every row's quote and signal request
    // waits for this symbol list, and the DB answer can sit behind the rest of
    // a page load (a browser opens six connections per host). The DB result
    // replaces it a moment later, and only that result is saved back
    // (the saveToLS effect waits for syncStatus "ok").
    if (pins.length === 0) {
      try {
        const lsPins = localStorage.getItem(LS_PINS);
        if (lsPins) {
          const lsGroups = localStorage.getItem(LS_GROUPS);
          const lsTags = localStorage.getItem(LS_TAGS);
          setGroups(lsGroups ? JSON.parse(lsGroups) : [DEFAULT_GROUP]);
          setPins(applySavedOrder(JSON.parse(lsPins)));
          setTags(lsTags ? JSON.parse(lsTags) : []);
          const savedSortKey = localStorage.getItem(LS_SORT_KEY);
          if (savedSortKey) restoreSort(savedSortKey);
        }
      } catch {
        /* unreadable copy — wait for the DB */
      }
    }
    loadFromDB();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // WATCHLIST's offline cache follows the atoms, so pins/moves made elsewhere
  // (global search, stock view, ADD row via usePinActions) reach it too.
  useEffect(() => {
    if (syncStatus !== "ok") return;
    markPinsHydrated();
    saveToLS(groups, pins, tags);
  }, [syncStatus, groups, pins, tags, saveToLS]);

  // All groups share per-symbol queries. Metadata edits/reordering do not refetch.
  const symbolKey = [...new Set(pins.map((p) => p.symbol))].sort().join(",");
  const signalSymbols = useMemo(() => (symbolKey ? symbolKey.split(",") : []), [symbolKey]);
  // Rows on screen (± one screen) get live ticks and the 60 s poll;
  // the rest stay rendered (ASK reads them) and refresh slowly.
  const rootRef = useRef<HTMLDivElement>(null);
  const visibleSymbols = useVisibleSymbols(rootRef);
  const {
    quotes,
    loading: loadingQuotes,
    errors: quoteErrors,
    loaded: quotesLoaded,
    total: quoteTotal,
    cached: quotesCached,
    cachedAgeMs: quotesCachedAgeMs,
  } = useWatchlistQuotes(signalSymbols, true, visibleSymbols);
  const {
    signals,
    isLoading: signalsLoading,
    errors: signalErrors,
    cached: signalsCached,
    tooShort: signalsTooShort,
  } = useWatchlistSignals(signalSymbols);
  // ── CRUD Handlers ─────────────────────────────────────────────────────────

  // Group writes are optimistic, but a failed write used to be swallowed by a
  // console.error: the group appeared, localStorage kept it, and the next
  // bootstrap overwrote state with what the DB actually had — so it silently
  // vanished. Every group mutation now rolls the optimistic state back and
  // surfaces the failure instead.
  const rollbackGroups = useCallback(
    (prevGroups: PinGroup[], prevPins: PinnedAsset[], msg: string, err: unknown) => {
      console.error(`[pins] ${msg}`, err);
      setGroups(prevGroups);
      setPins(prevPins);
      saveToLS(prevGroups, prevPins, tags);
      setMutError(msg);
    },
    [setGroups, setPins, saveToLS, tags]
  );

  const handleAddGroup = async (g: PinGroup) => {
    const prevGroups = groups;
    const newGroups = [...groups, g];
    setGroups(newGroups);
    saveToLS(newGroups, pins, tags);
    setMutError("");
    try {
      await apiPost("/api/pins/groups", {
        id: g.id,
        name: g.name,
        color: g.color,
        sort_order: newGroups.length - 1,
      });
    } catch (err) {
      rollbackGroups(prevGroups, pins, `Create group "${g.name}" failed`, err);
    }
  };

  const handleRenameGroup = async (id: string, patch: { name?: string; color?: string }) => {
    const prevGroups = groups;
    const newGroups = groups.map((g) => (g.id === id ? { ...g, ...patch } : g));
    setGroups(newGroups);
    saveToLS(newGroups, pins, tags);
    setMutError("");
    try {
      await apiPatch(`/api/pins/groups/${encodeURIComponent(id)}`, patch);
    } catch (err) {
      rollbackGroups(prevGroups, pins, "Rename group failed", err);
    }
  };

  const handleDeleteGroup = async (id: string) => {
    if (groups.length <= 1) return;
    const prevGroups = groups;
    const prevPins = pins;
    const fallback = groups.find((g) => g.id !== id)?.id ?? groups[0].id;
    const newGroups = groups.filter((g) => g.id !== id);
    const newPins = pins.map((p) => (p.groupId === id ? { ...p, groupId: fallback } : p));
    setGroups(newGroups);
    setPins(newPins);
    saveToLS(newGroups, newPins, tags);
    setMutError("");
    if (filterGroup === id) setFilterGroup("all");
    try {
      await apiDelete(`/api/pins/groups/${encodeURIComponent(id)}`);
    } catch (err) {
      rollbackGroups(prevGroups, prevPins, "Delete group failed", err);
    }
  };

  // Add (or MOVE, when the symbol is already pinned) through the shared hook:
  // optimistic, rolled back and reported on failure, one PUT per pin.
  const { pin: pinTo } = usePinActions();
  const pinError = useAtomValue(pinErrorAtom);
  useEffect(() => {
    if (pinError) setMutError(pinError);
  }, [pinError]);

  const handleAddPin = async (rawSymbol: string, target: PinTarget, extras: PinExtras) => {
    const symbol = rawSymbol.trim().toUpperCase();
    const already = pins.some((p) => p.symbol === symbol);
    let price: number | null = null;
    if (!already) {
      const cached = queryClient.getQueryData<Quote>(quoteQueryOptions(symbol).queryKey);
      const fetchedAt =
        queryClient.getQueryState(quoteQueryOptions(symbol).queryKey)?.dataUpdatedAt ?? 0;
      price = Date.now() - fetchedAt < 60_000 ? (cached?.regularMarketPrice ?? null) : null;
    }
    setShowAddRow(false);
    setMutError("");
    // Membership is saved immediately; a slow quote cannot delay the write.
    const result = await pinTo(
      symbol,
      target,
      price != null ? { ...extras, priceAtPin: price } : extras
    );
    if (!result) return; // usePinActions rolled back; pinError shows in the header
    if (result.action === "created" && price == null) {
      try {
        // Joins the row/chart query; no second or third quote request on ADD.
        const quote = await queryClient.fetchQuery(quoteQueryOptions(symbol));
        await apiPatch(`/api/pins/assets/${encodeURIComponent(result.pin.id)}`, {
          price_at_pin: quote.regularMarketPrice,
        });
        setPins((current) =>
          current.map((p) =>
            p.id === result.pin.id ? { ...p, priceAtPin: quote.regularMarketPrice } : p
          )
        );
      } catch {
        // The pin is already saved. Missing entry price must remain unknown.
      }
    }
  };

  const handleDeletePin = async (id: string) => {
    const newPins = pins.filter((p) => p.id !== id);
    setPins(newPins);
    setEditingId(null);
    saveToLS(groups, newPins, tags);
    try {
      await apiDelete(`/api/pins/assets/${encodeURIComponent(id)}`);
    } catch (err) {
      console.error(err);
    }
  };

  const handleSaveEdit = async (id: string, updates: Partial<PinnedAsset>) => {
    const newPins = pins.map((p) => (p.id === id ? { ...p, ...updates } : p));
    setPins(newPins);
    saveToLS(groups, newPins, tags);
    try {
      const patchBody: Record<string, unknown> = {};
      if (updates.groupId !== undefined) patchBody.group_id = updates.groupId;
      if (updates.comment !== undefined) patchBody.comment = updates.comment;
      if (updates.buyTarget !== undefined) patchBody.buy_target = updates.buyTarget ?? null;
      if (updates.sellTarget !== undefined) patchBody.sell_target = updates.sellTarget ?? null;
      if (updates.priority !== undefined) patchBody.priority = updates.priority;
      await apiPatch(`/api/pins/assets/${encodeURIComponent(id)}`, patchBody);
      if (updates.tags !== undefined) {
        const oldPin = pins.find((p) => p.id === id);
        const oldTags = new Set(oldPin?.tags ?? []);
        const newTags = new Set(updates.tags);
        for (const tid of newTags) {
          if (!oldTags.has(tid))
            await apiPost(
              `/api/pins/assets/${encodeURIComponent(id)}/tags/${encodeURIComponent(tid)}`,
              {}
            );
        }
        for (const tid of oldTags) {
          if (!newTags.has(tid))
            await apiDelete(
              `/api/pins/assets/${encodeURIComponent(id)}/tags/${encodeURIComponent(tid)}`
            );
        }
      }
    } catch (err) {
      console.error("[handleSaveEdit]", err);
    }
  };

  /**
   * Shift+click pops the symbol into a floating chart window instead of
   * navigating. Kept here rather than threaded through a prop because every
   * caller of this component wants the same behaviour, and the row click
   * handlers below have several call sites.
   */
  const handleSymbolClick = (
    symbol: string,
    e?: { shiftKey?: boolean; altKey?: boolean; metaKey?: boolean }
  ) => {
    if (e?.shiftKey) {
      openChartWindow({ symbol });
      return;
    }
    if (onSymbolClick) {
      onSymbolClick(symbol, e);
    } else {
      setStockSymbol(symbol);
      setCurrentView("stock");
    }
  };

  const handleCreateTag = async (t: PinTag) => {
    const newTags = [...tags, t];
    setTags(newTags);
    saveToLS(groups, pins, newTags);
    try {
      await apiPost("/api/pins/tags", { id: t.id, name: t.name, color: t.color });
    } catch (err) {
      console.error(err);
    }
  };

  const handleDeleteTag = async (tagId: string) => {
    const newTags = tags.filter((t) => t.id !== tagId);
    const newPins = pins.map((p) => ({
      ...p,
      tags: (p.tags ?? []).filter((tid) => tid !== tagId),
    }));
    setTags(newTags);
    setPins(newPins);
    saveToLS(groups, newPins, newTags);
    try {
      await apiDelete(`/api/pins/tags/${encodeURIComponent(tagId)}`);
    } catch (err) {
      console.error(err);
    }
  };

  // Stable handles for the memoised compact rows — the handlers above are
  // re-created every render, which would re-render every row on each quote tick.
  const handlersRef = useRef({ open: handleSymbolClick, remove: handleDeletePin });
  handlersRef.current = { open: handleSymbolClick, remove: handleDeletePin };
  const stableOpen = useCallback(
    (symbol: string, e?: { shiftKey?: boolean; altKey?: boolean; metaKey?: boolean }) =>
      handlersRef.current.open(symbol, e),
    []
  );
  const stableRemove = useCallback((id: string) => handlersRef.current.remove(id), []);

  // ── Sorting ─────────────────────────────────────────────────────────────

  const handleSort = (key: string) => {
    const dir: "asc" | "desc" =
      sortKey === key
        ? sortDir === "asc"
          ? "desc"
          : "asc"
        : DESC_FIRST_SORTS.has(key)
          ? "desc"
          : "asc";
    setSortKey(key);
    setSortDir(dir);
    try {
      localStorage.setItem(LS_SORT_KEY, key);
      localStorage.setItem(LS_SORT_DIR, dir);
    } catch {}
  };

  const getSortValue = useCallback(
    (pin: PinnedAsset, key: string): number | string => {
      const q = quotes[pin.symbol];
      const s = signals[pin.symbol];
      switch (key) {
        case "symbol":
          return pin.symbol;
        case "price":
          return extendedSessionMove(q)?.price ?? q?.regularMarketPrice ?? 0;
        case "pctChange": {
          const ext = extendedSessionMove(q);
          return (ext ? ext.pct : q?.regularMarketChangePercent) ?? 0;
        }
        case "volume":
          return q?.regularMarketVolume ?? 0;
        case "score":
          return s?.score ?? -99;
        default:
          return 0;
      }
    },
    [quotes, signals]
  );

  // ── Derived ─────────────────────────────────────────────────────────────

  const filteredPins = useMemo(
    () => (filterGroup === "all" ? pins : pins.filter((p) => p.groupId === filterGroup)),
    [pins, filterGroup]
  );

  // ── Drag-to-reorder ─────────────────────────────────────────────────────

  const handleReorder = useCallback(
    async (fromIdx: number, toIdx: number, patch?: Partial<PinnedAsset>) => {
      if (fromIdx === toIdx && !patch) return;
      const displayed =
        sortKey === "manual"
          ? filteredPins
          : [...filteredPins].sort((a, b) => {
              const va = getSortValue(a, sortKey);
              const vb = getSortValue(b, sortKey);
              const cmp =
                typeof va === "string"
                  ? va.localeCompare(vb as string)
                  : (va as number) - (vb as number);
              return sortDir === "asc" ? cmp : -cmp;
            });
      const reordered = [...displayed];
      const [picked] = reordered.splice(fromIdx, 1);
      // A drop onto a row of another group also moves it into that group.
      const moved = patch ? { ...picked, ...patch } : picked;
      reordered.splice(toIdx, 0, moved);
      const reorderedIds = new Set(reordered.map((p) => p.id));
      const remaining = pins.filter((p) => !reorderedIds.has(p.id));
      const newPins = [...reordered, ...remaining];
      setPins(newPins);
      setSortKey("manual");
      saveToLS(groups, newPins, tags);
      saveOrder(newPins);
      try {
        const orderPayload = newPins.map((p, i) => ({ id: p.id, sort_order: i }));
        await apiPatch("/api/pins/assets/reorder", { order: orderPayload });
      } catch {
        /* backend may not support this endpoint yet */
      }
      if (patch?.groupId !== undefined) {
        try {
          await apiPatch(`/api/pins/assets/${encodeURIComponent(moved.id)}`, {
            group_id: patch.groupId,
          });
        } catch (err) {
          console.error("[handleReorder] group move", err);
          setMutError(`Move ${moved.symbol} to group failed`);
        }
      }
    },
    [pins, filteredPins, sortKey, sortDir, groups, tags, saveToLS, setPins, getSortValue]
  );

  // Group move only — order and the active sort stay as they are. Used by a
  // drop on a group header, and by a drop on another group's row while a
  // column sort is on (reordering there would throw the sort away).
  const handleMoveToGroup = useCallback(
    async (pinId: string, groupId: string) => {
      const pin = pins.find((p) => p.id === pinId);
      if (!pin || pin.groupId === groupId) return;
      const prevPins = pins;
      const newPins = pins.map((p) => (p.id === pinId ? { ...p, groupId } : p));
      setPins(newPins);
      saveToLS(groups, newPins, tags);
      try {
        await apiPatch(`/api/pins/assets/${encodeURIComponent(pinId)}`, { group_id: groupId });
      } catch (err) {
        console.error("[handleMoveToGroup]", err);
        setPins(prevPins);
        saveToLS(groups, prevPins, tags);
        setMutError(`Move ${pin.symbol} to group failed`);
      }
    },
    [pins, groups, tags, saveToLS, setPins]
  );

  const sortedPins = useMemo(
    () =>
      sortKey === "manual"
        ? filteredPins
        : [...filteredPins].sort((a, b) => {
            const va = getSortValue(a, sortKey);
            const vb = getSortValue(b, sortKey);
            const cmp =
              typeof va === "string"
                ? va.localeCompare(vb as string)
                : (va as number) - (vb as number);
            return sortDir === "asc" ? cmp : -cmp;
          }),
    [filteredPins, sortKey, sortDir, getSortValue]
  );

  const pageCount = Math.max(1, Math.ceil(sortedPins.length / pageSize));
  const currentPage = Math.min(page, pageCount - 1);
  const pageOffset = currentPage * pageSize;
  const displayedPins = sortedPins.slice(pageOffset, pageOffset + pageSize);
  // drag-to-reorder. Callbacks are stable (ref-backed) so the
  // memoised rows only re-render when their own drag highlight changes.
  const dragFromRef = useRef<number | null>(null);
  const reorderCtx = useRef({
    reorder: handleReorder,
    moveToGroup: handleMoveToGroup,
    list: sortedPins,
    grouped: false,
    manual: false,
  });
  reorderCtx.current = {
    reorder: handleReorder,
    moveToGroup: handleMoveToGroup,
    list: sortedPins,
    grouped: groups.length > 1 && filterGroup === "all",
    manual: sortKey === "manual",
  };
  const rowDragStart = useCallback((idx: number) => {
    dragFromRef.current = idx;
    // Deferred: the drag reveals empty-group headers, and Chrome cancels a drag
    // whose dragstart handler shifts the layout under the pointer.
    setTimeout(() => {
      if (dragFromRef.current === idx) setDragIdx(idx);
    }, 0);
  }, []);
  const rowDragOver = useCallback((idx: number) => {
    setDragOverIdx(idx);
    setDragOverGroup(null);
  }, []);
  const rowDragEnd = useCallback(() => {
    dragFromRef.current = null;
    setDragIdx(null);
    setDragOverIdx(null);
    setDragOverGroup(null);
  }, []);
  const rowDrop = useCallback(
    (toIdx: number) => {
      const from = dragFromRef.current;
      rowDragEnd();
      if (from == null) return;
      const { reorder, moveToGroup, list, grouped, manual } = reorderCtx.current;
      const src = list[from];
      const dst = list[toIdx];
      if (!src || !dst) return;
      const crossGroup = grouped && src.groupId !== dst.groupId;
      // Under a column sort the row's place is decided by the sort, so a drop
      // into another group changes the group and nothing else.
      if (crossGroup && !manual) {
        moveToGroup(src.id, dst.groupId);
        return;
      }
      reorder(from, toIdx, crossGroup ? { groupId: dst.groupId } : undefined);
    },
    [rowDragEnd]
  );
  const groupDragOver = useCallback((groupId: string) => {
    setDragOverGroup(groupId);
    setDragOverIdx(null);
  }, []);
  const groupDrop = useCallback(
    (groupId: string) => {
      const from = dragFromRef.current;
      const { moveToGroup, list } = reorderCtx.current;
      rowDragEnd();
      const src = from == null ? undefined : list[from];
      if (src) moveToGroup(src.id, groupId);
    },
    [rowDragEnd]
  );

  const totalAlerts = pins.filter((p) => {
    const q = quotes[p.symbol];
    if (!q) return false;
    return (
      (p.buyTarget != null && q.regularMarketPrice <= p.buyTarget) ||
      (p.sellTarget != null && q.regularMarketPrice >= p.sellTarget)
    );
  }).length;

  // Signal roll-up for the header bar
  const signalCounts = useMemo(() => {
    const counts = {
      up: 0,
      down: 0,
      breakouts: 0,
      breakdowns: 0,
      freshCross: 0,
      overbought: 0,
      oversold: 0,
      volSpike: 0,
    };
    for (const pin of pins) {
      const s = signals[pin.symbol];
      if (!s) continue;
      if (s.trend.state === "UP") counts.up++;
      else if (s.trend.state === "DOWN") counts.down++;
      if (s.breakout.state === "UP") counts.breakouts++;
      else if (s.breakout.state === "DOWN") counts.breakdowns++;
      if (s.flags.includes("MACD_CROSS_FRESH")) counts.freshCross++;
      if (s.rsi.state === "OB") counts.overbought++;
      else if (s.rsi.state === "OS") counts.oversold++;
      if (s.flags.includes("VOL_SPIKE")) counts.volSpike++;
    }
    return counts;
  }, [pins, signals]);

  // ── Render ────────────────────────────────────────────────────────────────

  return (
    <div
      ref={rootRef}
      // how many rows get live data (useVisibleSymbols); "all" until measured
      data-wl-live={visibleSymbols === null ? "all" : visibleSymbols.length}
      className="border"
      style={{ borderColor: colors.border, background: "#000" }}
    >
      {/* ── Section header ── */}
      <div
        className="flex flex-wrap items-center gap-1 px-1 py-0.5 border-b"
        style={{ borderColor: colors.border, background: "#111" }}
      >
        {/* No caption and no count here: the panel's WATCH tab carries both. */}
        {/* Actions sit first: the panel is used squeezed, and when they lived
            after the signal summary ADD/GRP were clipped off the right edge. */}
        <div className="flex items-center gap-1 shrink-0">
          <button
            aria-pressed={showAddRow}
            type="button"
            title="Add symbol"
            className="flex items-center gap-0.5 text-[9px] px-1.5 py-0.5 border font-bold hover:opacity-80"
            style={{ borderColor: `${colors.accent}44`, color: colors.accent }}
            onClick={() => setShowAddRow((v) => !v)}
          >
            <Plus className="h-2.5 w-2.5" />
            ADD
          </button>

          <div className="relative">
            <button
              aria-pressed={showGroupMgr}
              type="button"
              title="Groups — create, rename, recolour, delete"
              className="flex items-center gap-0.5 text-[9px] px-1 py-0.5 border font-bold hover:opacity-80"
              style={{
                borderColor: showGroupMgr ? colors.accent : colors.border,
                color: showGroupMgr ? colors.accent : colors.textSecondary,
              }}
              onClick={() => setShowGroupMgr((v) => !v)}
            >
              <Layers className="h-2.5 w-2.5" />
              GRP
            </button>
            {showGroupMgr && (
              <GroupManagerPanel
                groups={groups}
                pins={pins}
                colors={colors}
                onCreateGroup={handleAddGroup}
                onRenameGroup={handleRenameGroup}
                onDeleteGroup={handleDeleteGroup}
                onClose={() => setShowGroupMgr(false)}
              />
            )}
          </div>

          {/* Group filter */}
          {groups.length > 1 && (
            <select
              className="text-[9px] px-1 py-0.5 border font-mono max-w-[72px]"
              style={{
                background: colors.background,
                color: colors.text,
                borderColor: colors.border,
              }}
              value={filterGroup}
              onChange={(e) => {
                setFilterGroup(e.target.value);
                setPage(0);
              }}
            >
              <option value="all">ALL</option>
              {groups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name.toUpperCase()}
                </option>
              ))}
            </select>
          )}
        </div>
        <div className="flex-1 basis-0 min-w-0 flex items-center gap-1.5 overflow-hidden whitespace-nowrap">
          {totalAlerts > 0 && (
            <span
              className="text-[9px] px-1.5 py-0 font-bold animate-pulse flex items-center gap-0.5"
              style={{ background: "#ef444420", color: "#ef4444", border: "1px solid #ef444440" }}
              title={`${totalAlerts} price target${totalAlerts === 1 ? "" : "s"} hit`}
            >
              <AlertTriangle className="h-2.5 w-2.5" />
              {totalAlerts}
            </span>
          )}

          <WatchlistAlertsBadge colors={colors} />

          {/* Signal summary — what the daily scan flagged across the whole list */}
          {pins.length > 0 && (
            <div
              className="flex items-center gap-2 text-[9px] font-mono"
              style={{ color: colors.textSecondary }}
            >
              {signalsLoading ? (
                <span className="flex items-center gap-0.5">
                  <Loader2 className="h-2.5 w-2.5 animate-spin" />
                  SCAN
                </span>
              ) : (
                <>
                  <span>
                    TREND:<span style={{ color: "#4ade80" }}>▲{signalCounts.up}</span>
                    <span>/</span>
                    <span style={{ color: "#f87171" }}>▼{signalCounts.down}</span>
                  </span>
                  {signalCounts.breakouts > 0 && (
                    <span style={{ color: "#4ade80" }}>BRK {signalCounts.breakouts}</span>
                  )}
                  {signalCounts.breakdowns > 0 && (
                    <span style={{ color: "#f87171" }}>BRKDN {signalCounts.breakdowns}</span>
                  )}
                  {signalCounts.freshCross > 0 && (
                    <span style={{ color: colors.accent }}>MACD× {signalCounts.freshCross}</span>
                  )}
                  {signalCounts.overbought > 0 && (
                    <span style={{ color: "#ff9900" }}>OB {signalCounts.overbought}</span>
                  )}
                  {signalCounts.oversold > 0 && (
                    <span style={{ color: "#4ade80" }}>OS {signalCounts.oversold}</span>
                  )}
                  {signalCounts.volSpike > 0 && (
                    <span style={{ color: "#ff9900" }}>VOL⇧ {signalCounts.volSpike}</span>
                  )}
                </>
              )}
            </div>
          )}

          {syncStatus === "syncing" && (
            <span
              className="flex items-center gap-0.5 text-[8px]"
              style={{ color: colors.textSecondary }}
            >
              <Loader2 className="h-2.5 w-2.5 animate-spin" />
              SYNC
            </span>
          )}
          {syncStatus === "ok" && (
            <span className="text-[8px]" style={{ color: "#4ade8066" }}>
              DB
            </span>
          )}
          {syncStatus === "error" && (
            <span className="text-[8px]" title={syncError} style={{ color: "#f8717166" }}>
              LOCAL
            </span>
          )}
          {mutError && (
            <button
              type="button"
              title={`${mutError} — change was rolled back. Click to dismiss.`}
              className="flex items-center gap-0.5 text-[8px] px-1 border"
              style={{ color: "#f87171", borderColor: "#f8717166" }}
              onClick={() => setMutError("")}
            >
              <AlertTriangle className="h-2.5 w-2.5" />
              {mutError.toUpperCase()}
              <X className="h-2 w-2" />
            </button>
          )}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <div className="relative">
            <button
              aria-pressed={showTagMgr}
              type="button"
              title="Tags"
              className="flex items-center gap-0.5 text-[9px] px-1 py-0.5 border font-bold hover:opacity-80"
              style={{ borderColor: colors.border, color: colors.textSecondary }}
              onClick={() => setShowTagMgr((v) => !v)}
            >
              <Tag className="h-2.5 w-2.5" />
            </button>
            {showTagMgr && (
              <TagManagerPanel
                tags={tags}
                colors={colors}
                onCreateTag={handleCreateTag}
                onDeleteTag={handleDeleteTag}
                onClose={() => setShowTagMgr(false)}
              />
            )}
          </div>
        </div>
      </div>

      <div>
        {/* Add / Edit forms — shown above the list */}
        {showAddRow && (
          <AddCardForm
            groupId={groups[0]?.id ?? "watchlist"}
            groups={groups}
            colors={colors}
            onAdd={handleAddPin}
            onCancel={() => setShowAddRow(false)}
          />
        )}
        {editingId &&
          !showAddRow &&
          (() => {
            const editPin = pins.find((p) => p.id === editingId);
            return editPin ? (
              <EditCardForm
                pin={editPin}
                groups={groups}
                allTags={tags}
                colors={colors}
                onSave={handleSaveEdit}
                onCancel={() => setEditingId(null)}
                onDelete={handleDeletePin}
              />
            ) : null;
          })()}

        {pins.length === 0 && !showAddRow && (
          <div className="py-4 text-center" style={{ color: colors.textSecondary }}>
            <div className="text-[10px]">
              No symbols. Press <span style={{ color: colors.accent }}>+ADD</span> or pin from
              EQUITY view.
            </div>
          </div>
        )}

        {/* Progress line only until everything has loaded, or while an update is delayed — a
              permanent "PRICES 17/17 · SIGNALS 17/17" cost a row for nothing. */}
        {quoteTotal > 0 &&
          (quotesLoaded < quoteTotal ||
            quotesCached > 0 ||
            Object.keys(quoteErrors).length > 0 ||
            signalErrors.length > 0) && (
            <output
              className="px-2 py-1 text-[9px] flex flex-wrap gap-x-3"
              style={{ color: colors.textSecondary }}
            >
              <span>
                PRICES {quotesLoaded}/{quoteTotal}
                {quotesCached > 0 && (
                  <span
                    style={{ color: "#f59e0b" }}
                    title="Shown from this browser's last session until the fresh quote arrives"
                  >
                    {` · ${quotesCached} cached ${fmtCachedAge(quotesCachedAgeMs)}`}
                  </span>
                )}
                {loadingQuotes ? " · updating" : ""}
              </span>
              <span>
                SIGNALS {Object.keys(signals).length}/{quoteTotal}
                {signalsCached > 0 && signalsLoading ? ` · ${signalsCached} cached` : ""}
                {signalsLoading ? " · updating" : ""}
                {signalsTooShort.length > 0 && (
                  <span
                    title={`Listed too recently for signals — fewer than 30 daily bars: ${signalsTooShort.join(", ")}`}
                  >
                    {` · ${signalsTooShort.length} too new`}
                  </span>
                )}
              </span>
              {(Object.keys(quoteErrors).length > 0 || signalErrors.length > 0) && (
                <span
                  style={{ color: "#f59e0b" }}
                  title={[...Object.values(quoteErrors), ...signalErrors].join("\n")}
                >
                  UPDATE DELAYED · {Object.keys(quoteErrors).length} prices / {signalErrors.length}{" "}
                  signals — previous values retained
                </span>
              )}
            </output>
          )}
        {pageCount > 1 && (
          <div
            className="px-2 py-1 flex items-center justify-between text-[10px]"
            style={{ color: colors.textSecondary }}
          >
            <button
              type="button"
              disabled={currentPage === 0}
              onClick={() => setPage(currentPage - 1)}
              className="disabled:opacity-30"
            >
              ← PREV
            </button>
            <span>
              {pageOffset + 1}–{Math.min(pageOffset + pageSize, sortedPins.length)} /{" "}
              {sortedPins.length} · sorted across the full list
            </span>
            <button
              type="button"
              disabled={currentPage + 1 === pageCount}
              onClick={() => setPage(currentPage + 1)}
              className="disabled:opacity-30"
            >
              NEXT →
            </button>
          </div>
        )}

        {/* ── The list — MARKET MONITOR grammar ─────────────────── */}
        {pins.length > 0 &&
          (() => {
            const sortHead = (label: string, key: string, left = false) => (
              // biome-ignore lint/a11y/useKeyWithClickEvents: sort header in a dense board; keyboard sorting is not built for it yet
              <th
                className={`px-1 py-0 cursor-pointer select-none hover:opacity-80 ${left ? "text-left" : "text-right"}`}
                style={{ color: sortKey === key ? "#00FFFF" : undefined }}
                onClick={() => handleSort(key)}
              >
                {label}
                {sortKey === key ? (sortDir === "asc" ? "▲" : "▼") : ""}
              </th>
            );
            // More than one group and no filter → groups become foldable
            // sections like MARKET MONITOR's regions; sort order holds inside each.
            // While a row is being dragged every group shows its header —
            // empty ones too — because the header is where a group move lands.
            const draggedPin = dragIdx != null ? sortedPins[dragIdx] : undefined;
            const hoverRowGroup = dragOverIdx != null ? sortedPins[dragOverIdx]?.groupId : null;
            const dropGroupId = draggedPin ? (dragOverGroup ?? hoverRowGroup ?? null) : null;
            const sections =
              groups.length > 1 && filterGroup === "all"
                ? groups
                    .map((g) => ({
                      group: g as PinGroup | null,
                      rows: displayedPins.filter((p) => p.groupId === g.id),
                    }))
                    .filter((sec) => sec.rows.length > 0 || draggedPin)
                : [{ group: null as PinGroup | null, rows: displayedPins }];
            const cols = COMPACT_COLS;
            const rowFor = (pin: PinnedAsset) => {
              const idx = pageOffset + displayedPins.indexOf(pin);
              return (
                <CompactWatchRow
                  key={pin.id}
                  pin={pin}
                  quote={quotes[pin.symbol]}
                  score={signals[pin.symbol]?.score}
                  quoteError={quoteErrors[pin.symbol]}
                  colors={colors}
                  tagNames={tags
                    .filter((t) => pin.tags?.includes(t.id))
                    .map((t) => t.name)
                    .join(", ")}
                  onOpen={stableOpen}
                  onEdit={setEditingId}
                  onRemove={stableRemove}
                  index={idx}
                  isDragging={dragIdx === idx}
                  isDragOver={dragOverIdx === idx && dragIdx !== idx}
                  onDragStartRow={rowDragStart}
                  onDragOverRow={rowDragOver}
                  onDropRow={rowDrop}
                  onDragEndRow={rowDragEnd}
                />
              );
            };
            return (
              <table className={TICK_TABLE} style={{ borderCollapse: "collapse" }}>
                <thead>
                  <tr
                    className={TICK_HEAD}
                    style={{ background: "#050505", color: colors.textSecondary }}
                  >
                    {sortHead("SYM", "symbol", true)}
                    {sortHead("LAST", "price")}
                    {sortHead("CHG", "pctChange")}
                    {sortHead("VOL", "volume")}
                    {sortHead("SIG", "score")}
                  </tr>
                </thead>
                <tbody>
                  {sections.map(({ group, rows }) => {
                    if (!group) return rows.map(rowFor);
                    const folded = foldedGroups.includes(group.id);
                    const isDropTarget =
                      dropGroupId === group.id && draggedPin?.groupId !== group.id;
                    return [
                      <tr
                        key={`g-${group.id}`}
                        onDragOver={(e) => {
                          if (!draggedPin) return;
                          e.preventDefault();
                          e.dataTransfer.dropEffect = "move";
                          groupDragOver(group.id);
                        }}
                        onDrop={(e) => {
                          if (!draggedPin) return;
                          e.preventDefault();
                          groupDrop(group.id);
                        }}
                      >
                        {/* biome-ignore lint/a11y/useKeyWithClickEvents: the fold header mirrors MARKET MONITOR's RegionHeader; a keyboard fold is not built yet */}
                        <td
                          colSpan={cols}
                          className={`px-1 py-0 cursor-pointer hover:bg-[#141414] ${TICK_REGION}`}
                          style={{
                            background: isDropTarget ? "#00FFFF1f" : "#0a0a0a",
                            color: group.color,
                            borderBottom: `1px solid ${colors.border}`,
                            boxShadow: isDropTarget ? "inset 0 0 0 1px #00FFFF" : undefined,
                          }}
                          title="Drop a row here to move it into this group"
                          onClick={() => toggleGroupFold(group.id)}
                        >
                          {folded ? "▸" : "▾"} {group.name.toUpperCase()}{" "}
                          <span style={{ color: colors.textSecondary }}>{rows.length}</span>
                          {isDropTarget && draggedPin && (
                            <span style={{ color: "#00FFFF" }}> ← {draggedPin.symbol}</span>
                          )}
                        </td>
                      </tr>,
                      ...(folded ? [] : rows.map(rowFor)),
                    ];
                  })}
                </tbody>
              </table>
            );
          })()}
      </div>
    </div>
  );
});
