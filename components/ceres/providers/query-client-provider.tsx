"use client";

import {
  QueryClient,
  QueryClientProvider as ReactQueryClientProvider,
} from "@tanstack/react-query";
import { useState } from "react";
import { shouldRetry } from "../lib/api";

export function QueryClientProvider({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            // Configure default options for all queries
            staleTime: 1000 * 60, // 60s — aligned with Python backend CACHE_TTL=60
            gcTime: 1000 * 60 * 60, // 1 hour
            refetchOnWindowFocus: false,
            refetchOnReconnect: true,
            refetchIntervalInBackground: false,
            // A 4xx from lib/api.ts is not asked again (the server would refuse it the same way).
            retry: shouldRetry(1),
            retryDelay: (attemptIndex) => Math.min(1000 * 2 ** attemptIndex, 30000), // Exponential backoff
            // Enable structural sharing for better performance
            structuralSharing: true,
          },
          mutations: {
            // Never sent again by itself: a write that got no answer may have been done.
            // Retrying made a second alert rule, a second paid model run, a second SMS code.
            retry: false,
            // Optimistic updates will be handled at the component level
          },
        },
      })
  );

  return <ReactQueryClientProvider client={queryClient}>{children}</ReactQueryClientProvider>;
}
