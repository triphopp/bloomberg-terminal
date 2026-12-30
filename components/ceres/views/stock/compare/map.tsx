"use client";

/**
 * Every company of the group as a dot, any two measures against each other. Each axis says what it
 * measures and which end is the good one; the dashed lines are the group's middles, and the corner
 * where both are good is tinted. The company on screen has its two figures written on the axes. One
 * beyond the axis is a ring on its edge, and the figure on hover is its own.
 */

import { type MouseEvent, useEffect, useRef, useState } from "react";
import {
  type Company,
  type Dot,
  type Peers,
  type Tone,
  ends,
  figure,
  highEnd,
  named,
  stretch,
  tickLabel,
  ticks,
} from "./read";

const PAD = { left: 52, right: 14, top: 40, bottom: 58 };
const HEIGHT = 440;
/** The largest companies carry a name; a sector of 600 would be a page of them. */
const NAMES = 45;
const has = (n: number | null | undefined): n is number => n != null;
const INK = { good: "fill-bb-up-soft", bad: "fill-bb-down-soft", none: "fill-bb-text-sec" };
const ink = (t: Tone) => INK[t ?? "none"];
const other = (t: Tone): Tone => (t === "good" ? "bad" : t === "bad" ? "good" : null);

export function PeerMap({
  data,
  x,
  y,
  picked,
  onOpen,
}: {
  data: Peers;
  /** Positions in `measures`. */
  x: number;
  y: number;
  picked: readonly string[];
  onOpen: (symbol: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [over, setOver] = useState<string | null>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const seen = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)));
    seen.observe(el);
    return () => seen.disconnect();
  }, []);

  const { symbol, measures, standing } = data;
  const drawn = data.companies.filter((c) => has(c.values[x]) && has(c.values[y]));
  const kept = drawn.filter((c) => c.symbol === symbol);
  const span = (i: number) =>
    stretch(
      drawn.map((c) => c.values[i] as number),
      standing[i],
      kept.map((c) => c.values[i] as number)
    );
  const [sx, sy] = [span(x), span(y)];
  const right = Math.max(PAD.left + 1, width - PAD.right);
  const bottom = HEIGHT - PAD.bottom;
  const part = (n: number, [from, to]: [number, number]) =>
    Math.min(1, Math.max(0, (n - from) / (to - from)));
  const beyond = (n: number, [from, to]: [number, number]) => n < from || n > to;
  const px = (n: number) => PAD.left + part(n, sx) * (right - PAD.left);
  const py = (n: number) => bottom - part(n, sy) * (bottom - PAD.top);

  const rank = (c: Company) => (c.symbol === symbol ? 0 : picked.includes(c.symbol) ? 1 : 2);
  const dots = drawn
    .map((c) => ({
      c,
      symbol: c.symbol,
      x: px(c.values[x] as number),
      y: py(c.values[y] as number),
      off: beyond(c.values[x] as number, sx) || beyond(c.values[y] as number, sy),
    }))
    .sort((a, b) => rank(a.c) - rank(b.c)); // largest first within each, as the companies come
  const names = named(dots, right + PAD.right, 1 + picked.length, NAMES);
  const nearest = (e: MouseEvent<SVGSVGElement>): Dot | null => {
    const at = e.currentTarget.getBoundingClientRect();
    const [mx, my] = [e.clientX - at.left, e.clientY - at.top];
    let best: Dot | null = null;
    let gap = 24 * 24;
    for (const d of dots) {
      const far = (d.x - mx) ** 2 + (d.y - my) ** 2;
      if (far < gap) [best, gap] = [d, far];
    }
    return best;
  };
  const shown = dots.find((d) => d.symbol === over);
  const [mx, my] = [standing[x].middle, standing[y].middle];
  const own = dots.find((d) => d.symbol === symbol);
  const [highX, highY] = [highEnd(measures[x]), highEnd(measures[y])];
  const [endsX, endsY] = [ends(measures[x]), ends(measures[y])];
  // The corner good on both, from the two middles outwards.
  const corner = has(mx) &&
    has(my) &&
    highX &&
    highY && {
      x: highX === "good" ? px(mx) : PAD.left,
      width: highX === "good" ? right - px(mx) : px(mx) - PAD.left,
      y: highY === "good" ? PAD.top : py(my),
      height: highY === "good" ? py(my) - PAD.top : bottom - py(my),
    };
  // A tick under the company's own figure, or under the middle's, would be read as one number.
  const clearX = (n: number) => !own || Math.abs(px(n) - own.x) > 34;
  const clearY = (n: number) => !own || Math.abs(py(n) - own.y) > 12;

  return (
    <div ref={box} className="relative min-w-0">
      {/* biome-ignore lint/a11y/useKeyWithClickEvents: every company opens by keyboard in ALL COMPANIES */}
      <svg
        width={width}
        height={HEIGHT}
        className={`block ${over ? "cursor-pointer" : ""}`}
        onPointerMove={(e) => setOver(nearest(e)?.symbol ?? null)}
        onPointerLeave={(e) => e.pointerType === "mouse" && setOver(null)}
        onClick={(e) => {
          // A finger has no hover: its first tap shows the figures, the second opens the company.
          const at = nearest(e)?.symbol ?? null;
          if (at !== over) setOver(at);
          else if (at && at !== symbol) onOpen(at);
        }}
      >
        <title>{`${measures[y].label} against ${measures[x].label}, ${drawn.length} companies`}</title>
        {corner && <rect {...corner} fillOpacity={0.09} className="fill-bb-up-soft" />}
        {ticks(sx).map((n) => (
          <g key={`x${n}`}>
            <line x1={px(n)} x2={px(n)} y1={PAD.top} y2={bottom} className="stroke-bb-border" />
            {clearX(n) && (
              <text
                x={px(n)}
                y={bottom + 16}
                textAnchor="middle"
                className="fill-bb-text text-[11px]"
              >
                {tickLabel(measures[x], n)}
              </text>
            )}
          </g>
        ))}
        {ticks(sy).map((n) => (
          <g key={`y${n}`}>
            <line x1={PAD.left} x2={right} y1={py(n)} y2={py(n)} className="stroke-bb-border" />
            {clearY(n) && (
              <text
                x={PAD.left - 7}
                y={py(n) + 4}
                textAnchor="end"
                className="fill-bb-text text-[11px]"
              >
                {tickLabel(measures[y], n)}
              </text>
            )}
          </g>
        ))}
        <text x={0} y={12} className="fill-bb-text text-[11px] font-bold">
          ↑ {measures[y].label}
          <tspan dx={8} className={`font-normal ${ink(highY)}`}>
            up = {endsY[1]}
          </tspan>
          <tspan dx={8} className={`font-normal ${ink(other(highY))}`}>
            down = {endsY[0]}
          </tspan>
        </text>
        <text
          x={right}
          y={HEIGHT - 8}
          textAnchor="end"
          className="fill-bb-text text-[11px] font-bold"
        >
          <tspan className={`font-normal ${ink(other(highX))}`}>left = {endsX[0]}</tspan>
          <tspan dx={8} className={`font-normal ${ink(highX)}`}>
            right = {endsX[1]}
          </tspan>
          <tspan dx={8}>{measures[x].label} →</tspan>
        </text>
        {has(mx) && (
          <line
            x1={px(mx)}
            x2={px(mx)}
            y1={PAD.top}
            y2={bottom}
            strokeDasharray="4 3"
            className="stroke-bb-text-sec"
          />
        )}
        {has(mx) && (
          <text
            x={px(mx)}
            y={PAD.top - 5}
            textAnchor={px(mx) > right - 60 ? "end" : "middle"}
            className="fill-bb-text-sec text-[10px]"
          >
            middle {figure(measures[x], mx)}
          </text>
        )}
        {has(my) && (
          <line
            x1={PAD.left}
            x2={right}
            y1={py(my)}
            y2={py(my)}
            strokeDasharray="4 3"
            className="stroke-bb-text-sec"
          />
        )}
        {has(my) && (
          <text x={right} y={py(my) - 4} textAnchor="end" className="fill-bb-text-sec text-[10px]">
            middle {figure(measures[y], my)}
          </text>
        )}
        {own && (
          <g className="pointer-events-none">
            <line
              x1={own.x}
              x2={own.x}
              y1={own.y}
              y2={bottom}
              strokeOpacity={0.6}
              className="stroke-bb-accent"
            />
            <line
              x1={PAD.left}
              x2={own.x}
              y1={own.y}
              y2={own.y}
              strokeOpacity={0.6}
              className="stroke-bb-accent"
            />
            <text
              x={own.x}
              y={bottom + 16}
              textAnchor="middle"
              className="fill-bb-accent text-[11px] font-bold"
            >
              {figure(measures[x], own.c.values[x])}
            </text>
            <text
              x={PAD.left - 7}
              y={own.y + 4}
              textAnchor="end"
              className="fill-bb-accent text-[11px] font-bold"
            >
              {figure(measures[y], own.c.values[y])}
            </text>
          </g>
        )}
        {[...dots].reverse().map((d) => {
          const r = rank(d.c);
          return (
            <circle
              key={d.symbol}
              cx={d.x}
              cy={d.y}
              r={r === 0 ? 6 : r === 1 ? 5 : dots.length > 150 ? 3 : 4}
              strokeWidth={d.symbol === over || d.off ? 2 : 1}
              className={`${d.symbol === over ? "stroke-bb-text" : d.off ? (r === 1 ? "stroke-bb-blue" : "stroke-bb-text-dim") : "stroke-bb-bg"} ${d.off ? "fill-bb-bg" : r === 0 ? "fill-bb-accent" : r === 1 ? "fill-bb-blue" : "fill-bb-text-sec"}`}
            />
          );
        })}
        {dots
          .filter((d) => names.has(d.symbol))
          .map((d) => (
            <text
              key={d.symbol}
              x={names.get(d.symbol) === "left" ? d.x - 8 : d.x + 8}
              textAnchor={names.get(d.symbol) === "left" ? "end" : "start"}
              y={d.y + 3}
              className={`text-[11px] ${rank(d.c) < 2 ? "fill-bb-text font-bold" : "fill-bb-text-sec"}`}
            >
              {d.symbol.replace(/\.BK$/, "")}
            </text>
          ))}
      </svg>
      <div className="flex min-h-[30px] flex-wrap items-baseline gap-x-4 pt-1 text-[10px] text-bb-text-sec">
        {shown ? (
          <>
            <b className="text-bb-text">{shown.symbol}</b>
            <span>{shown.c.name}</span>
            <span>
              {measures[x].label}{" "}
              <b className="text-bb-text">{figure(measures[x], shown.c.values[x])}</b>
            </span>
            <span>
              {measures[y].label}{" "}
              <b className="text-bb-text">{figure(measures[y], shown.c.values[y])}</b>
            </span>
            <span>{figure(measures[0], shown.c.values[0], shown.c)}</span>
            {shown.c.about && <span className="w-full truncate">{shown.c.about}</span>}
          </>
        ) : (
          <span>
            {corner && "Green corner = the better half on both · "}ring on the edge = further out
            than the axis · {drawn.length} of {data.companies.length} have both figures · click one
            to open it
          </span>
        )}
      </div>
    </div>
  );
}
