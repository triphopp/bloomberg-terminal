"use client";

/**
 * Says which row of the ROTATION chart each symbol is drawn on (2026-12-24).
 * The list is the user's (`backend/portfolio_themes.py`), never in code: a new
 * holding is named here until somebody places it. By theme every traded symbol
 * is listed; by sector only an ETF or a future, which has no sector of its own.
 */

import type { components } from "@/lib/api-types.gen";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { apiGet, apiSend, errorText } from "../../../lib/api";

type Rotation = components["schemas"]["RotationOut"];
type Placement = Rotation["placements"][number];
type Themes = components["schemas"]["RotationThemesOut"];

const API = "/api/v2/portfolio/themes";
const NEW = "\u0000new";
const FIELD = "bg-black text-[9px] font-mono border border-bb-border-mid outline-none px-1";

export function RotationPlacer({
  group,
  placements,
  choices,
}: {
  group: "theme" | "sector";
  placements: Placement[];
  choices: string[];
}) {
  const [open, setOpen] = useState(false);
  const [showClosed, setShowClosed] = useState(false);
  /** The symbol whose new theme / label is being typed. */
  const [naming, setNaming] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [view, setView] = useState("");
  const client = useQueryClient();
  const byTheme = group === "theme";

  const list = useQuery<Themes>({
    queryKey: ["rotation-themes"],
    queryFn: ({ signal }) => apiGet<Themes>(API, signal),
    enabled: open && byTheme,
  });
  const save = useMutation({
    mutationFn: (run: () => Promise<unknown>) => run(),
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: ["portfolio-rotation"] }),
        client.invalidateQueries({ queryKey: ["rotation-themes"] }),
      ]),
  });

  const place = (symbol: string, to: string | null) =>
    byTheme
      ? apiSend(`${API}/symbol`, "PUT", { symbol, theme: to })
      : apiSend(`${API}/sector`, "PUT", { symbol, sector: to });

  const choose = (symbol: string, to: string) => {
    setNaming(to === NEW ? symbol : null);
    setName("");
    setView("");
    if (to !== NEW) save.mutate(() => place(symbol, to || null));
  };
  const saveNew = (symbol: string) =>
    save.mutate(
      async () => {
        const label = name.trim();
        if (byTheme) await apiSend(API, "POST", { name: label, view });
        await place(symbol, byTheme ? label.replace(/\s+/g, " ").toUpperCase() : label);
      },
      { onSuccess: () => setNaming(null) }
    );

  const asked = placements.filter((p) => p.open && !p.placed);
  const closed = placements.filter((p) => !p.open);
  const rows = showClosed ? placements : placements.filter((p) => p.open);
  const used = new Set(Object.values(list.data?.symbols ?? {}));
  const empty = (list.data?.themes ?? []).filter((t) => !used.has(t.name));
  const what = byTheme ? "ธีม" : " sector ";
  if (!placements.length) return null;

  return (
    <div className="mt-2 text-[9px] font-mono">
      <div className="flex items-center gap-3 flex-wrap">
        {asked.length > 0 && (
          <span className="text-bb-accent">
            ยังไม่ได้จัด{what.trimEnd()}: {asked.map((p) => p.symbol).join(" · ")}
          </span>
        )}
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className={`font-bold ${open || asked.length ? "text-bb-accent" : "text-bb-text-sec"}`}
        >
          {open ? "ปิด" : `จัด${what.trimEnd()}`}
        </button>
        {save.isPending && <span className="text-bb-text-sec">กำลังบันทึก…</span>}
        {save.error && (
          <span role="alert" className="text-bb-down">
            {errorText(save.error)}
          </span>
        )}
      </div>

      {open && (
        <>
          <div className="mt-2 grid gap-x-6 gap-y-1 grid-cols-[repeat(auto-fill,minmax(230px,1fr))]">
            {rows.map((p) => (
              <div key={p.symbol} className="flex items-center gap-2 flex-wrap">
                <span
                  className={`w-[72px] truncate ${p.open && !p.placed ? "text-bb-accent" : p.open ? "text-bb-text" : "text-bb-text-sec"}`}
                  title={p.symbol}
                >
                  {p.symbol}
                </span>
                <select
                  aria-label={`${what.trimStart()}ของ ${p.symbol}`}
                  className={`${FIELD} text-bb-text w-[140px]`}
                  value={naming === p.symbol ? NEW : p.placed ? p.key : ""}
                  disabled={save.isPending}
                  onChange={(e) => choose(p.symbol, e.target.value)}
                >
                  <option value="">{byTheme ? "— ยังไม่ได้จัด —" : "— ยังไม่ได้บอก —"}</option>
                  {choices.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                  <option value={NEW}>+ {what.trimStart()}ใหม่…</option>
                </select>
                {naming === p.symbol && (
                  <form
                    className="flex items-center gap-2 w-full"
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (name.trim()) saveNew(p.symbol);
                    }}
                  >
                    <input
                      aria-label={`ชื่อ${what}ใหม่`}
                      placeholder="ชื่อ"
                      maxLength={byTheme ? 13 : 40}
                      className={`${FIELD} text-bb-text w-[72px]`}
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                    />
                    {byTheme && (
                      <input
                        aria-label="เดิมพันเรื่องอะไร"
                        placeholder="เดิมพันเรื่องอะไร"
                        maxLength={160}
                        className={`${FIELD} text-bb-text w-[140px]`}
                        value={view}
                        onChange={(e) => setView(e.target.value)}
                      />
                    )}
                    <button
                      type="submit"
                      disabled={!name.trim() || save.isPending}
                      className="font-bold text-bb-accent disabled:opacity-40"
                    >
                      บันทึก
                    </button>
                  </form>
                )}
              </div>
            ))}
          </div>
          <div className="mt-2 flex items-center gap-3 flex-wrap text-bb-text-sec">
            {closed.length > 0 && (
              <button
                type="button"
                aria-pressed={showClosed}
                onClick={() => setShowClosed((v) => !v)}
                className={showClosed ? "text-bb-accent" : ""}
              >
                ตัวที่ไม่ได้ถือแล้ว ({closed.length})
              </button>
            )}
            {empty.map((t) => (
              <button
                key={t.name}
                type="button"
                disabled={save.isPending}
                onClick={() =>
                  save.mutate(() => apiSend(`${API}?name=${encodeURIComponent(t.name)}`, "DELETE"))
                }
                title={`${t.view} — ไม่มีหุ้นอยู่ในธีมนี้`}
              >
                ✕ ลบธีมว่าง {t.name}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
