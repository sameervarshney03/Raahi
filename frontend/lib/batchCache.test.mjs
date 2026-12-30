import test from "node:test";
import assert from "node:assert/strict";
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { refreshBatchCache, retainBatchData } from "./batchCache.ts";

test("batch replacement clears old inactive plans and refetches mounted data, even with a reused ID", async () => {
  const client = new QueryClient();
  const key = ["plansCompare", "S1", "demo"];
  const old = { count: 60 };
  const current = { count: 20 };
  client.setQueryData(key, old);
  client.setQueryData(["simState", "demo"], { count: 60 });
  client.setQueryData(["private-auth"], { authenticated: true });
  const observer = new QueryObserver(client, { queryKey: key, queryFn: async () => current, staleTime: Infinity });
  const unsubscribe = observer.subscribe(() => {});
  try {
    assert.deepEqual(observer.getCurrentResult().data, old);
    await refreshBatchCache(client);
    assert.deepEqual(observer.getCurrentResult().data, current);
    assert.equal(client.getQueryData(["simState", "demo"]), undefined);
    assert.deepEqual(client.getQueryData(["private-auth"]), { authenticated: true });
  } finally {
    unsubscribe();
    client.clear();
  }
});

test("baseline changes retain data only within the same active batch", () => {
  const data = { count: 60 };
  const key = ["plansCompare", "S1", "demo"];
  assert.equal(retainBatchData(data, key, "demo"), data);
  assert.equal(retainBatchData(data, key, "custom"), undefined);
  assert.equal(retainBatchData(data, key, undefined), undefined);
});
