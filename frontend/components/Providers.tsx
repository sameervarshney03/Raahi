"use client";

import React, { useEffect, useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { batchChangeKey, refreshBatchCache } from "@/lib/batchCache";

export function Providers({ children }: { children: React.ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 10_000,
            refetchOnWindowFocus: false,
          },
        },
      })
  );
  useEffect(() => {
    const handleBatchChange = (event: StorageEvent) => {
      if (event.key === batchChangeKey && event.newValue) void refreshBatchCache(client);
    };
    window.addEventListener("storage", handleBatchChange);
    return () => window.removeEventListener("storage", handleBatchChange);
  }, [client]);
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
