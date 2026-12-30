"use client";

import type { components } from "@/lib/api-types.gen";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiSend } from "../lib/api";
import { HEARTBEAT_KEY, type Heartbeat, useHeartbeat } from "./useHeartbeat";

// Generated from backend/api_schemas.py (ProvidersOut) — never hand-written.
export type ProviderStatus = components["schemas"]["ProviderStatus"];
type ProvidersResponse = components["schemas"]["ProvidersOut"];

const selectProviders = (h: Heartbeat) => (h.providers ?? null) as ProvidersResponse | null;

/**
 * Quote-provider status + controls for the header switch.
 * Status rides the 15s heartbeat; the backend caches provider health for 30s,
 * so the faster poll costs no extra vendor probes.
 */
export function useProviders() {
  const qc = useQueryClient();

  const query = useHeartbeat(selectProviders);

  const setActive = useMutation({
    meta: { failed: "The quote provider was not switched" },
    mutationFn: (name: string) => apiSend("/api/providers/active", "POST", { name }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: HEARTBEAT_KEY });
      // Refresh market data so the new provider's numbers show immediately.
      qc.invalidateQueries({ queryKey: ["marketData"] });
    },
  });

  const setAutoFailover = useMutation({
    meta: { failed: "Auto-failover was not changed" },
    mutationFn: (enabled: boolean) => apiSend("/api/providers/auto-failover", "POST", { enabled }),
    onSuccess: () => qc.invalidateQueries({ queryKey: HEARTBEAT_KEY }),
  });

  return {
    providers: query.data?.providers ?? [],
    active: query.data?.active,
    isLoading: query.isLoading,
    setActive: setActive.mutate,
    setAutoFailover: setAutoFailover.mutate,
    switching: setActive.isPending,
  };
}
