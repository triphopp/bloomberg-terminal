import type { components } from "@/lib/api-types.gen";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { apiGet, apiSend } from "../lib/api";

export type SettingsOut = components["schemas"]["SettingsOut"];
export type SettingRow = components["schemas"]["SettingRow"];
export type SettingKey = components["schemas"]["SettingKey"];

const KEY = ["app-settings"];
const URL = "/api/settings";
/** The launcher needs a few seconds to see the backend gone, and the start itself ~10. */
const GIVE_UP_MS = 90_000;

/** backend/.env as far as the page may see it, one write at a time, and the restart. */
export function useSettings() {
  const client = useQueryClient();
  // started_at of the process that was told to restart; another one answering = done.
  const [leaving, setLeaving] = useState<string | null>(null);
  const [late, setLate] = useState(false);

  const query = useQuery({
    queryKey: KEY,
    queryFn: ({ signal }) => apiGet<SettingsOut>(URL, signal),
    refetchInterval: leaving ? 1500 : false,
    retry: leaving ? false : undefined,
  });

  const startedAt = query.data?.started_at;
  useEffect(() => {
    if (!leaving) return;
    if (startedAt && startedAt !== leaving) {
      setLeaving(null);
      // Other views may have asked while nobody answered.
      void client.invalidateQueries();
      return;
    }
    const t = setTimeout(() => {
      setLeaving(null);
      setLate(true);
    }, GIVE_UP_MS);
    return () => clearTimeout(t);
  }, [leaving, startedAt, client]);

  // error-ok: the row that was changed says it (controls.tsx useSave)
  const save = useMutation({
    mutationFn: (v: { name: string; value: string }) => apiSend<SettingsOut>(URL, "POST", v),
    onSuccess: (data, { name }) => {
      client.setQueryData(KEY, data);
      if (name.startsWith("EARNINGS_BRIEF"))
        void client.invalidateQueries({ queryKey: ["calendar"] });
    },
  });

  // error-ok: the line at the bottom of SettingsWindow says it
  const restart = useMutation({
    mutationFn: () => apiSend("/api/dev/restart", "POST"),
    onMutate: () => setLate(false),
    onSuccess: () => setLeaving(startedAt ?? "unknown"),
  });

  return { query, save, restart, restarting: leaving !== null, late };
}
