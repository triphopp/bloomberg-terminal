"use client";

import { type ReactNode, useEffect, useState } from "react";

import { DONE_KEY, HOST, type Snapshot, nextStep, toImport, urlOn } from "@/lib/storage-handoff";

/**
 * Holds the terminal back until the saved settings have moved from the app's
 * old host to `ceres.localhost` (lib/storage-handoff.ts has the why). Every
 * panel reads localStorage when it first renders, so the copy must land first.
 * On any other host (localhost, a LAN address) it renders at once.
 */
export function StorageHandoff({
  children,
  fallback,
}: { children: ReactNode; fallback: ReactNode }) {
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let stay = true; // false = this page is navigating away; keep the fallback up
    const done = () => {
      if (stay) setReady(true);
    };
    const step = nextStep(window.location, localStorage.getItem(DONE_KEY) !== null);

    const run = async () => {
      switch (step.kind) {
        case "ready":
          return;
        case "send": {
          const items: Snapshot = {};
          for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i);
            const v = k === null ? null : localStorage.getItem(k);
            if (k !== null && v !== null) items[k] = v;
          }
          let ticket = "none";
          if (Object.keys(items).length > 0) {
            const r = await fetch("/api/storage-handoff", {
              method: "POST",
              headers: { "content-type": "application/json" },
              body: JSON.stringify(items),
            });
            // Could not hand over: stay on the old host, which still works.
            if (!r.ok) return;
            ticket = ((await r.json()) as { ticket: string }).ticket;
          }
          stay = false;
          window.location.replace(urlOn(HOST, window.location, ticket));
          return;
        }
        case "take": {
          const r = await fetch(`/api/storage-handoff?ticket=${encodeURIComponent(step.ticket)}`, {
            cache: "no-store",
          });
          if (r.ok) {
            const { items } = (await r.json()) as { items: Snapshot };
            for (const [k, v] of Object.entries(
              toImport((key) => localStorage.getItem(key), items)
            )) {
              localStorage.setItem(k, v);
            }
          }
          localStorage.setItem(DONE_KEY, new Date().toISOString());
          window.history.replaceState(null, "", urlOn(HOST, window.location, null));
          return;
        }
        case "done":
          localStorage.setItem(DONE_KEY, new Date().toISOString());
          window.history.replaceState(null, "", urlOn(HOST, window.location, null));
          return;
        case "collect":
          stay = false;
          window.location.replace(step.url);
          return;
      }
    };

    run()
      .catch(() => {
        // A failed hand-over must never keep the terminal from opening; on the new host
        // mark it done so a broken old host cannot bounce every visit.
        if (step.kind !== "send") localStorage.setItem(DONE_KEY, "failed");
        stay = true;
      })
      .finally(done);
  }, []);

  return ready ? <>{children}</> : <>{fallback}</>;
}
