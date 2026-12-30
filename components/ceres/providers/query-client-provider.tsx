"use client";

import {
  MutationCache,
  QueryCache,
  QueryClient,
  QueryClientProvider as ReactQueryClientProvider,
} from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { shouldRetry } from "../lib/api";
import { type MutationMeta, failedText, isOurBug } from "../lib/query-errors";
import { reportError } from "../lib/report-error";

declare module "@tanstack/react-query" {
  interface Register {
    mutationMeta: MutationMeta;
  }
}

export function QueryClientProvider({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        // Beside what the component shows (lib/query-errors.ts).
        queryCache: new QueryCache({
          onError: (error, query) => {
            if (isOurBug(error)) reportError("error", error, `query ${query.queryKey[0]}`);
          },
        }),
        mutationCache: new MutationCache({
          onError: (error, _variables, _result, mutation) => {
            const text = failedText(mutation.meta, error);
            if (text) toast.error(text);
            if (isOurBug(error)) reportError("error", error, "write");
          },
        }),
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
