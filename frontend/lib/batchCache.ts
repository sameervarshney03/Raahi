import type { QueryClient, QueryKey } from "@tanstack/react-query";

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
