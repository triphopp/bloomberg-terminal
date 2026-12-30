"use client";

import { type ReactNode, useEffect, useState } from "react";
import type { SettingKey, SettingRow } from "./useSettings";

type Save = (value: string) => Promise<void>;

const FIELD =
  "min-w-0 border border-bb-border bg-transparent px-2 py-1 text-bb-text outline-none focus:border-bb-accent";

/** One setting: what it is on the left, its value on the right. */
export function Row({
  label,
  hint,
  notes = [],
  error = null,
  children,
}: {
  label: ReactNode;
  hint?: ReactNode;
  notes?: string[];
  error?: string | null;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1.5 border-t border-bb-border py-2.5">
      <div className="min-w-[200px] flex-1">
        <div className="text-bb-text">{label}</div>
        {hint && <div className="text-[11px] text-bb-text-sec">{hint}</div>}
        {notes.map((n) => (
          <div key={n} className="text-[11px] text-bb-warn">
            {n}
          </div>
        ))}
        {error && (
          <div role="alert" className="text-[11px] text-bb-down-soft">
            {error}
          </div>
        )}
      </div>
      {children}
    </div>
  );
}

/** What the settings after it are about. */
export function Heading({ children }: { children: ReactNode }) {
  return <h3 className="pb-1.5 pt-5 font-bold text-bb-text-sec first:pt-0">{children}</h3>;
}

/** Answers side by side, the one in use lit. */
export function Options<T extends string | number | boolean>({
  label,
  options,
  value,
  disabled = false,
  onPick,
}: {
  label: string;
  options: readonly (readonly [T, string])[];
  value: T;
  disabled?: boolean;
  onPick: (value: T) => void;
}) {
  return (
    <fieldset aria-label={label} className="flex flex-wrap gap-x-4 gap-y-1">
      {options.map(([v, text]) => {
        const on = v === value;
        return (
          <button
            key={String(v)}
            type="button"
            aria-pressed={on}
            disabled={disabled}
            onClick={() => !on && onPick(v)}
            className={`disabled:opacity-50 ${on ? "font-bold text-bb-accent" : "text-bb-text-sec hover:text-bb-text"}`}
          >
            {text}
          </button>
        );
      })}
    </fieldset>
  );
}

function notesOf(x: { locked: boolean; pending: boolean }): string[] {
  if (x.locked) return ["ตั้งไว้ในตัวแปรของเครื่อง แก้จากหน้านี้ไม่ได้"];
  return x.pending ? ["บันทึกแล้ว จะเริ่มใช้หลังรีสตาร์ต backend"] : [];
}

/** Up to three answers are read at a glance; more go in a menu. */
function Choice({ s, busy, onSave }: { s: SettingRow; busy: boolean; onSave: Save }) {
  // A value typed into the file by hand is shown as it is, not as the default.
  const options = s.options.some((o) => o.value === s.value)
    ? s.options
    : [...s.options, { value: s.value, label: `${s.value} (ตั้งเองในไฟล์)` }];
  if (options.length > 3) {
    return (
      <select
        aria-label={s.label}
        value={s.value}
        disabled={busy || s.locked}
        onChange={(e) => void onSave(e.target.value)}
        className="border border-bb-border px-2 py-1 disabled:opacity-50"
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    );
  }
  return (
    <Options
      label={s.label}
      options={options.map((o) => [o.value, o.label] as const)}
      value={s.value}
      disabled={busy || s.locked}
      onPick={(v) => void onSave(v)}
    />
  );
}

/** Typed values: nothing is sent until SAVE or Enter. */
function Typed({ s, busy, onSave }: { s: SettingRow; busy: boolean; onSave: Save }) {
  const [draft, setDraft] = useState(s.value);
  useEffect(() => setDraft(s.value), [s.value]);
  const changed = draft.trim() !== s.value;
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (changed && !busy) void onSave(draft);
      }}
      className="flex flex-wrap items-center gap-2"
    >
      {changed && (
        <button
          type="submit"
          disabled={busy}
          className="font-bold text-bb-accent disabled:opacity-50"
        >
          บันทึก
        </button>
      )}
      <input
        aria-label={s.label}
        type={s.kind === "date" ? "date" : "text"}
        inputMode={s.kind !== "number" ? undefined : s.decimals ? "decimal" : "numeric"}
        placeholder={s.kind === "symbols" ? "เช่น SPY,QQQ" : undefined}
        value={draft}
        disabled={s.locked}
        spellCheck={false}
        autoComplete="off"
        onChange={(e) => setDraft(e.target.value)}
        className={`${FIELD} ${s.kind === "symbols" ? "w-56" : s.kind === "date" ? "w-36" : "w-24 text-right"} disabled:opacity-50`}
      />
      {s.unit && <span className="text-bb-text-sec">{s.unit}</span>}
    </form>
  );
}

function useSave(send: Save) {
  const [error, setError] = useState<string | null>(null);
  const save: Save = async (value) => {
    setError(null);
    try {
      await send(value);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      throw e;
    }
  };
  return { error, save };
}

export function Setting({ s, busy, onSave }: { s: SettingRow; busy: boolean; onSave: Save }) {
  const { error, save } = useSave(onSave);
  const quiet: Save = (v) => save(v).catch(() => {}); // said under the label
  const Control = s.options.length ? Choice : Typed;
  const moved = s.kind === "number" && s.value !== s.default && !s.locked;
  return (
    <Row
      label={s.label}
      hint={
        <>
          {s.hint}
          {moved && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void quiet(s.default)}
              className={`text-bb-accent disabled:opacity-50 ${s.hint ? "ml-2" : ""}`}
            >
              {s.default ? `กลับไปใช้ ${s.default}` : "กลับไปใช้ตามแผน"}
            </button>
          )}
        </>
      }
      notes={notesOf(s)}
      error={error}
    >
      <Control s={s} busy={busy} onSave={quiet} />
    </Row>
  );
}

/** A key goes in and is never shown again: the backend says only whether there is one. */
export function KeyRow({ k, busy, onSave }: { k: SettingKey; busy: boolean; onSave: Save }) {
  const { error, save } = useSave(onSave);
  const [draft, setDraft] = useState("");
  return (
    <Row
      label={
        <>
          {k.label}{" "}
          <span className={k.is_set ? "text-bb-up-soft" : "text-bb-text-sec"}>
            {k.is_set ? "มีแล้ว" : "ยังไม่มี"}
          </span>
        </>
      }
      hint={
        <>
          {k.hint && `${k.hint} · `}
          <a href={k.url} target="_blank" rel="noreferrer" className="underline">
            ขอ key
          </a>
        </>
      }
      notes={notesOf(k)}
      error={error}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (draft.trim() && !busy) {
            save(draft).then(
              () => setDraft(""),
              () => {}
            );
          }
        }}
        className="flex items-center gap-2"
      >
        {draft.trim() && (
          <button
            type="submit"
            disabled={busy}
            className="font-bold text-bb-accent disabled:opacity-50"
          >
            บันทึก
          </button>
        )}
        <input
          type="password"
          aria-label={`${k.label} key`}
          placeholder={k.is_set ? "ใส่ key ใหม่เพื่อเปลี่ยน" : "วาง key ที่นี่"}
          value={draft}
          disabled={k.locked}
          maxLength={400}
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => setDraft(e.target.value)}
          className={`${FIELD} w-56 disabled:opacity-50`}
        />
      </form>
    </Row>
  );
}
