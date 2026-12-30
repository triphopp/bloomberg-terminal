"use client";
import { useQuery } from "@tanstack/react-query";
import { useAtom } from "jotai";
import type { CSSProperties } from "react";
import { useEffect, useRef, useState } from "react";
import { ACCOUNT_NAMES, subPortsAtom } from "../constants";
import type { Colors } from "../helpers";
import { portfolioQueries } from "../queries";
import type { Account } from "../types";

/** The sub-account tags of one account as the book has them, sorted. */
export function useSubPorts(accountId: string): string[] {
  const { data } = useQuery(portfolioQueries.accounts());
  return Array.isArray(data)
    ? ((data as Account[]).find((a) => a.id === accountId)?.sub_ports ?? [])
    : [];
}

// Dropdown of known sub-ports for a given account: those its trades already
// carry (from the backend) and those added here, persisted in localStorage.
// "+ Add new sub-port…" lets the user register a brand-new account number
// on the spot — no code edit needed, and it works for any account, not just
// Finansia (Dime, InnovestX, or any future account get the same feature).
export function SubPortSelect({
  accountId,
  value,
  onChange,
  colors,
  inputStyle,
}: {
  accountId: string;
  value: string;
  onChange: (v: string) => void;
  colors: Colors;
  inputStyle: CSSProperties;
}) {
  const [allSubs, setAllSubs] = useAtom(subPortsAtom);
  const [adding, setAdding] = useState(false);
  const [newPort, setNewPort] = useState("");
  const newPortRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (adding) newPortRef.current?.focus();
  }, [adding]);

  const accName = ACCOUNT_NAMES[accountId] ?? accountId;
  const inBook = useSubPorts(accountId);
  // The current value too, or a tag the list does not know would show as "none".
  const subs = [
    ...new Set([...inBook, ...(allSubs[accountId] ?? []), ...(value ? [value] : [])]),
  ].sort();

  const addPort = () => {
    const num = newPort.trim();
    if (!num) return;
    const label = `${accName} (${num})`;
    const existing = allSubs[accountId] ?? [];
    if (!existing.includes(label)) {
      setAllSubs({ ...allSubs, [accountId]: [...existing, label] });
    }
    onChange(label);
    setNewPort("");
    setAdding(false);
  };

  if (adding) {
    return (
      <div className="flex gap-1">
        <input
          ref={newPortRef}
          className="flex-1"
          style={inputStyle}
          placeholder="account no. e.g. 1000001"
          value={newPort}
          onChange={(e) => setNewPort(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") addPort();
            if (e.key === "Escape") setAdding(false);
          }}
        />
        <button
          type="button"
          onClick={addPort}
          className="text-[9px] px-1.5 font-bold"
          style={{ color: colors.accent }}
        >
          ✓
        </button>
        <button
          type="button"
          onClick={() => setAdding(false)}
          className="text-[9px] px-1.5"
          style={{ color: colors.textSecondary }}
        >
          ✕
        </button>
      </div>
    );
  }

  return (
    <select
      style={inputStyle}
      value={value}
      onChange={(e) => {
        if (e.target.value === "__add__") setAdding(true);
        else onChange(e.target.value);
      }}
    >
      <option value="">— none —</option>
      {subs.map((s) => (
        <option key={s} value={s}>
          {s.replace(`${accName} (`, "").replace(")", "")}
        </option>
      ))}
      <option value="__add__">+ Add new sub-port…</option>
    </select>
  );
}
