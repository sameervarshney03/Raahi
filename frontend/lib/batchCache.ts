import type { QueryClient, QueryKey } from "@tanstack/react-query";

export const batchChangeKey = "raahi_batch_changed";

// Same-origin tabs share the active demo. Send a change signal only, never
// the session identifier, batch contents or customer data.
export function notifyBatchChange() {
  try {
    window.localStorage.setItem(batchChangeKey, crypto.randomUUID());
  } catch {
    // Storage can be blocked. The normal health refresh remains available.
  }
}

/** A batch can be replaced with another batch using the same ID. Clear cached
 * data before refetching, including data from pages not currently mounted. */
export async function refreshBatchCache(client: QueryClient) {
  const predicate = (q: { queryKey: QueryKey }) =>
    typeof q.queryKey[0] === "string" && !q.queryKey[0].startsWith("private");
  await client.cancelQueries({ predicate });
  client.removeQueries({ predicate: q => predicate(q) && q.getObserversCount() === 0 });
  await client.resetQueries({ predicate });
}

/** Only preserve the previous comparison during a same-batch baseline change. */
export function retainBatchData<T>(previous: T | undefined, previousKey: QueryKey | undefined, batchId: string | undefined): T | undefined {
  return batchId !== undefined && previousKey?.[previousKey.length - 1] === batchId ? previous : undefined;
}
