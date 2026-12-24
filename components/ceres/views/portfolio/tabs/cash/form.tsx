"use client";
import { type CSSProperties, type ReactNode, useEffect, useRef } from "react";
import { fmtAmt } from "../../helpers";

// The parts every form of PORT → CASH is made of.

export const money = (n: number, currency = "THB") =>
  `${n < 0 ? "−" : ""}${currency === "THB" ? "฿" : "$"}${fmtAmt(Math.abs(n))}`;

/** One figure per currency, baht first — never added together. */
export const monies = (values: Record<string, number>): string[] =>
  Object.entries(values)
    .filter(([, n]) => n !== 0)
    .sort(([a], [b]) => Number(b === "THB") - Number(a === "THB"))
    .map(([currency, n]) => money(n, currency));

/** The same, one under the other. */
export function Monies({ values }: { values: Record<string, number> }) {
  const lines = monies(values);
  return lines.length ? lines.map((v) => <div key={v}>{v}</div>) : "—";
}

/** What a figure is made of: name and amount in two straight columns. */
export function Parts({ rows }: { rows: readonly (readonly [string, string])[] }) {
  return (
    <dl className="grid grid-cols-[auto_auto] justify-start gap-x-2 gap-y-0.5 text-[10px] sm:gap-x-4 sm:text-[11px]">
      {rows.map(([label, value]) => (
        <div key={label + value} className="contents">
          <dt>{label}</dt>
          <dd className="text-right font-mono">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export const FIELD =
  "w-full border border-bb-border bg-bb-hover px-1.5 py-1 font-mono text-[11px] text-bb-text";

/** For the shared pickers that take a style, not a class. */
export const FIELD_STYLE: CSSProperties = {
  background: "var(--bb-hover)",
  border: "1px solid var(--bb-border)",
  color: "var(--bb-text)",
  padding: "4px 6px",
  fontSize: "11px",
  fontFamily: "monospace",
  width: "100%",
};

// The headings, figures and switches of ui/Section.tsx, a size up: Thai at the
// 8 px of ANALYTICS cannot be read.

export function Heading({ sub, children }: { sub?: string; children: ReactNode }) {
  return (
    <>
      <h3 className="text-[13px] font-bold text-bb-accent">{children}</h3>
      {sub && <span className="text-[11px] text-bb-text-sec">{sub}</span>}
    </>
  );
}

export function Figure({
  label,
  value,
  sub,
  bad = false,
  title,
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  bad?: boolean;
  title?: string;
}) {
  return (
    <div className="min-w-0" title={title}>
      <div className="text-[11px] text-bb-text-sec">{label}</div>
      <div
        className={`mt-0.5 font-mono text-[17px] font-bold ${bad ? "text-bb-down-soft" : "text-bb-text"}`}
      >
        {value}
      </div>
      {sub && <div className="mt-0.5 text-[11px] text-bb-text-sec">{sub}</div>}
    </div>
  );
}

export function Choice<T extends string>({
  options,
  value,
  onChange,
}: {
  options: readonly (readonly [string, T])[];
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
      {options.map(([label, v]) => (
        <button
          type="button"
          key={v}
          onClick={() => onChange(v)}
          aria-pressed={value === v}
          className={`text-[11px] ${value === v ? "font-bold text-bb-accent" : "text-bb-text-sec"}`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

export function Field({
  id,
  label,
  className = "",
  children,
}: {
  id: string;
  label: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div className={`min-w-0 ${className}`}>
      <label htmlFor={id} className="mb-0.5 block text-[10px] text-bb-text-sec">
        {label}
      </label>
      {children}
    </div>
  );
}

export function FormShell({
  title,
  onSubmit,
  onCancel,
  busy,
  canSave = true,
  submitLabel = "Save",
  error,
  extra,
  children,
}: {
  title: string;
  onSubmit: () => void;
  onCancel: () => void;
  busy: boolean;
  canSave?: boolean;
  submitLabel?: string;
  error?: ReactNode;
  /** Beside the buttons: what saving this will come to. */
  extra?: ReactNode;
  children: ReactNode;
}) {
  // EDIT on a row far down the list opens the form above it.
  const ref = useRef<HTMLFormElement>(null);
  useEffect(() => {
    // In braces: newer Chrome answers with a promise, which React would call as the cleanup.
    ref.current?.scrollIntoView({ block: "nearest" });
  }, []);
  return (
    <form
      ref={ref}
      noValidate
      className="border-l-2 border-bb-accent bg-bb-surface px-4 py-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (!busy && canSave) onSubmit();
      }}
    >
      <div className="mb-2 text-[11px] font-bold text-bb-accent">{title}</div>
      {children}
      <div className="mt-3 flex flex-wrap items-center gap-4 text-[11px]">
        <button
          type="submit"
          disabled={busy || !canSave}
          className="font-bold text-bb-accent disabled:text-bb-text-dim"
        >
          {busy ? "Saving…" : submitLabel}
        </button>
        <button type="button" onClick={onCancel} className="text-bb-text-sec">
          Cancel
        </button>
        {extra && <span className="text-bb-text-sec">{extra}</span>}
      </div>
      {error && (
        <div role="alert" className="mt-2 text-[11px] text-bb-down-soft">
          {error}
        </div>
      )}
    </form>
  );
}

export interface AccountOption {
  id: string;
  name: string;
}

export function AccountSelect({
  id,
  value,
  onChange,
  accounts,
}: {
  id: string;
  value: string;
  onChange: (id: string) => void;
  accounts: readonly AccountOption[];
}) {
  return (
    <select id={id} className={FIELD} value={value} onChange={(e) => onChange(e.target.value)}>
      {accounts.map((a) => (
        <option key={a.id} value={a.id}>
          {a.name}
        </option>
      ))}
    </select>
  );
}
