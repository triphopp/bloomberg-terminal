import assert from "node:assert/strict";
import { test } from "node:test";

import {
  crosshairText,
  pickTicks,
  projectFutureTimes,
  tickKind,
  tickText,
  toUtcSeconds,
} from "../future-time-axis.ts";

const DAY = 86_400;
const utc = (iso: string) => Date.parse(`${iso}Z`) / 1000;
const iso = (sec: number) => new Date(sec * 1000).toISOString().slice(0, 16).replace("T", " ");

test("chart times read as UTC seconds", () => {
  assert.equal(toUtcSeconds("2026-11-27"), utc("2026-11-27T00:00"));
  assert.equal(toUtcSeconds({ year: 2026, month: 11, day: 27 }), utc("2026-11-27T00:00"));
  assert.equal(toUtcSeconds(1_700_000_000), 1_700_000_000);
  assert.equal(toUtcSeconds("garbage"), null);
});

test("daily stock bars skip weekends", () => {
  // Mon 2026-11-16 .. Fri 2026-11-27, weekdays only
  const times: number[] = [];
  for (let t = utc("2026-11-16T00:00"); t <= utc("2026-11-27T00:00"); t += DAY) {
    const dow = new Date(t * 1000).getUTCDay();
    if (dow !== 0 && dow !== 6) times.push(t);
  }
  const p = projectFutureTimes(times, 3);
  assert.equal(p.intraday, false);
  assert.deepEqual(p.times.map(iso), ["2026-11-30 00:00", "2026-12-01 00:00", "2026-12-02 00:00"]);
});

test("daily crypto bars keep weekends", () => {
  const times = Array.from({ length: 20 }, (_, i) => utc("2026-11-08T00:00") + i * DAY);
  const p = projectFutureTimes(times, 2);
  assert.deepEqual(p.times.map(iso), ["2026-11-28 00:00", "2026-11-29 00:00"]);
});

test("weekly and monthly bars step a week / a calendar month", () => {
  const weekly = Array.from({ length: 10 }, (_, i) => utc("2026-09-07T00:00") + i * 7 * DAY);
  assert.deepEqual(projectFutureTimes(weekly, 1).times.map(iso), ["2026-11-16 00:00"]);

  const monthly = ["2026-08-01", "2026-09-01", "2026-10-01", "2026-11-01"].map((d) =>
    utc(`${d}T00:00`)
  );
  assert.deepEqual(projectFutureTimes(monthly, 3).times.map(iso), [
    "2026-12-01 00:00",
    "2027-01-01 00:00",
    "2027-02-01 00:00",
  ]);
});

test("intraday bars repeat the session's times of day, then roll to the next weekday", () => {
  // 1h US session bars: 14:30 .. 20:30 UTC, Thu 26 and Fri 27 Nov (Fri cut short at 16:30)
  const session = ["14:30", "15:30", "16:30", "17:30", "18:30", "19:30", "20:30"];
  const times = [
    ...session.map((t) => utc(`2026-11-26T${t}`)),
    ...session.slice(0, 3).map((t) => utc(`2026-11-27T${t}`)),
  ];
  const p = projectFutureTimes(times, 6);
  assert.equal(p.intraday, true);
  assert.deepEqual(p.times.map(iso), [
    "2026-11-27 17:30",
    "2026-11-27 18:30",
    "2026-11-27 19:30",
    "2026-11-27 20:30",
    "2026-11-30 14:30",
    "2026-11-30 15:30",
  ]);
});

test("too few bars, no projection", () => {
  assert.deepEqual(projectFutureTimes([utc("2026-11-27T00:00")], 5).times, []);
});

test("tick kind is the coarsest unit that changed", () => {
  assert.equal(tickKind(utc("2026-12-31T00:00"), utc("2027-01-01T00:00")), 0);
  assert.equal(tickKind(utc("2026-11-30T00:00"), utc("2026-12-01T00:00")), 1);
  assert.equal(tickKind(utc("2026-12-01T00:00"), utc("2026-12-02T00:00")), 2);
  assert.equal(tickKind(utc("2026-12-01T14:30"), utc("2026-12-01T15:30")), 3);
});

test("tick text matches the library axis", () => {
  assert.equal(tickText(utc("2027-01-01T00:00"), 0, "en-US"), "2027");
  assert.equal(tickText(utc("2026-12-01T00:00"), 1, "en-US"), "Dec₁₂");
  assert.equal(tickText(utc("2026-12-08T00:00"), 2, "en-US"), "8");
  assert.equal(tickText(utc("2026-12-08T15:30"), 3, "en-US"), "15:30");
  assert.equal(crosshairText(utc("2026-12-08T00:00"), false), "08 Dec '26");
  assert.equal(crosshairText(utc("2026-12-08T15:30"), true), "08 Dec '26  15:30");
});

test("coarser ticks win a collision; nothing lands on the last bar", () => {
  const c = (x: number, kind: 0 | 1 | 2 | 3, text: string) => ({ x, kind, text, width: 20 });
  const picked = pickTicks(
    [c(90, 2, "28"), c(130, 2, "29"), c(140, 1, "Dec"), c(200, 2, "3"), c(260, 2, "8")],
    100
  );
  // "28" sits left of the guard; "29" collides with the month; the rest are clear.
  assert.deepEqual(
    picked.map((t) => t.text),
    ["Dec", "3", "8"]
  );
});
