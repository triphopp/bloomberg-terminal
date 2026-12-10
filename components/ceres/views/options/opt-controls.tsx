/**
 * OPT controls — three kinds of text that sat side by side in one colour and
 * could not be told apart (2026-12-10): a panel TAB (switches the panel), a
 * TOGGLE (changes what the panel shows) and plain TEXT (a title, a state, a
 * label). Still text only — no frame, no fill (`styles/globals.css`); the kind
 * is carried by case, size and marks:
 *
 *  - TAB     UPPERCASE bold, active = bright text + a thick accent underline,
 *            inactive = dim. Only tabs are underlined.
 *  - TOGGLE  `label` in lowercase, small and dim (it is never clickable), then
 *            the choices joined by a dim `/`; active = accent, inactive = grey,
 *            hover brightens.
 *  - LINK    a chip that opens another place ends in `›`.
 */
import { Fragment } from "react";
import type { ceresColors } from "../../lib/theme-config";

type Colors = typeof ceresColors.dark;

const ACCENT = "#FF9800";

/** The strip of panel tabs (TERM · GEX · 0DTE · TAPE). */
export function PanelTabs<T extends string>({
  tabs,
  value,
  onPick,
  colors,
}: {
  tabs: readonly (readonly [T, string])[];
  value: T;
  onPick: (v: T) => void;
  colors: Colors;
}) {
  return (
    <div
      role="tablist"
      className="flex flex-wrap items-end gap-x-4 px-2 pt-1 shrink-0 border-b text-[11px] font-bold tracking-wide whitespace-nowrap"
      style={{ borderColor: colors.border }}
    >
      {tabs.map(([id, label]) => {
        const on = value === id;
        return (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={on}
            aria-pressed={on}
            onClick={() => onPick(id)}
            className="cursor-pointer pt-0.5 pb-2 leading-none hover:opacity-80"
            style={{
              color: on ? colors.text : colors.textDimmed,
              textDecorationLine: on ? "underline" : "none",
              textDecorationColor: ACCENT,
              textDecorationThickness: 2,
              textUnderlineOffset: 4,
            }}
          >
            {label}
          </button>
        );
      })}
    </div>
  );
}

/** One labelled group of choices: `view LEVELS / PHASE`. */
export function ToggleGroup<T extends string | number>({
  label,
  options,
  value,
  onPick,
  colors,
  className = "",
}: {
  /** Shown lowercase and dim; omit for a group that needs no name. */
  label?: string;
  options: readonly (readonly [T, string, string?])[];
  value: T;
  onPick: (v: T) => void;
  colors: Colors;
  className?: string;
}) {
  return (
    <span className={`inline-flex items-baseline gap-0.5 text-[10px] ${className}`}>
      {label && (
        <span className="text-[9px] lowercase mr-0.5" style={{ color: colors.textDimmed }}>
          {label}
        </span>
      )}
      {options.map(([v, text, tip], i) => {
        const on = value === v;
        return (
          <Fragment key={String(v)}>
            {i > 0 && (
              <span aria-hidden style={{ color: "#333" }}>
                /
              </span>
            )}
            <button
              type="button"
              aria-pressed={on}
              onClick={() => onPick(v)}
              className="cursor-pointer hover:brightness-150"
              style={{ color: on ? ACCENT : colors.textSecondary }}
              title={tip}
            >
              {text}
            </button>
          </Fragment>
        );
      })}
    </span>
  );
}
