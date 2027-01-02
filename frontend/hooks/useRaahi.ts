"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "@/lib/api";
import { notifyBatchChange, refreshBatchCache, retainBatchData } from "@/lib/batchCache";
import { isSimulationSnapshot, newestSimulationSnapshot, simulationPollInterval } from "@/lib/simSnapshot";
import type { SimulationStateResponse } from "@/types/raahi";

export function useInvalidateAllRaahi() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries();
}

/** Clear batch-dependent caches even when a reset reuses an earlier batch ID. */
export function useRefreshBatchRaahi() {
  const qc = useQueryClient();
  return () => {
    notifyBatchChange();
    return refreshBatchCache(qc);
  };
}

export function useHealth() {
  return useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    retry: 1,
    retryDelay: 5_000,
    staleTime: 60_000,
    refetchInterval: (query) => query.state.status === "error" ? 15_000 : 60_000,
    refetchOnWindowFocus: true,
  });
}

function useApiContext() {
  const health = useHealth();
  return {
    ready: health.isSuccess && !health.isFetching && health.data?.status === "ok",
    batchId: health.data?.active_batch_id,
  };
}

export function useScenarios() {
  const { ready, batchId } = useApiContext();
  return useQuery({ queryKey: ["scenarios", batchId], queryFn: api.scenarios, retry: 1, enabled: ready });
}

export function usePlansCompare(baseline = "S1", retainPrevious = false) {
  const { ready, batchId } = useApiContext();
  return useQuery({
    queryKey: ["plansCompare", baseline, batchId],
    queryFn: () => api.comparePlans(baseline),
    placeholderData: retainPrevious ? (previous, previousQuery) => retainBatchData(previous, previousQuery?.queryKey, batchId) : undefined,
    retry: 1,
    enabled: ready,
  });
}

export function useRouteGeometry(plan = "D") {
  const { ready, batchId } = useApiContext();
  return useQuery({
    queryKey: ["routeGeometry", plan, batchId],
    queryFn: () => api.routeGeometry(plan),
    retry: 1,
    enabled: ready,
  });
}

export function useRiderAssignments(plan = "D", riderId = "all") {
  const { ready, batchId } = useApiContext();
  return useQuery({
    queryKey: ["riderAssignments", plan, riderId, batchId],
    queryFn: () => api.riderAssignments(plan, riderId),
    retry: 1,
    enabled: ready,
  });
}

export function useConsolidation(plan = "D") {
  const { ready, batchId } = useApiContext();
  return useQuery({
    queryKey: ["consolidation", plan, batchId],
    queryFn: () => api.consolidation(plan),
    retry: 1,
    enabled: ready,
  });
}

export function useAmazonRouting() {
  const { ready } = useApiContext();
  return useQuery({queryKey: ["amazonRouting"],queryFn: api.amazonRouting,retry: 1,enabled: ready});
}

export function useAmazonEvidence() {
  const { ready, batchId } = useApiContext();
  return useQuery({queryKey: ["amazonEvidence",batchId],queryFn: api.amazonEvidence,retry: 1,enabled: ready});
}

export function useRiskPredictions(plan = "D") {
  const { ready, batchId } = useApiContext();
  return useQuery({
    queryKey: ["riskPredictions", plan, batchId],
    queryFn: () => api.riskPredictions(plan),
    retry: 1,
    enabled: ready,
  });
}

export function useCostBreakdown(plan = "D") {
  const { ready, batchId } = useApiContext();
  return useQuery({
    queryKey: ["costBreakdown", plan, batchId],
    queryFn: () => api.costBreakdown(plan),
    retry: 1,
    enabled: ready,
  });
}

export function useSnapshots() {
  const { ready, batchId } = useApiContext();
  return useQuery({ queryKey: ["snapshots", batchId], queryFn: api.snapshots, retry: 1, enabled: ready });
}

export function useRiderOutcomes() {
  const { ready, batchId } = useApiContext();
  return useQuery({ queryKey: ["riderOutcomes", batchId], queryFn: api.riderOutcomes, retry: 1, enabled: ready });
}

export function useBenchmarks() {
  const { ready, batchId } = useApiContext();
  return useQuery({ queryKey: ["benchmarks", batchId], queryFn: api.benchmarks, retry: 1, enabled: ready });
}

export function useIncidents(simulationId?: string) {
  const { ready, batchId } = useApiContext();
  const client = useQueryClient();
  return useQuery({
    queryKey: ["incidents", simulationId, batchId],
    queryFn: async ({ signal }) => {
      try {
        return (await api.incidents(signal)).filter(item => item.simulation_id === simulationId);
      } catch (error) {
        // A batch switch may race an in-flight request or a missed storage event.
        if (error instanceof ApiError && error.status === 409) {
          void client.invalidateQueries({ queryKey: ["health"] });
        }
        throw error;
      }
    },
    enabled: ready && !!simulationId,
    refetchInterval: query => query.state.error instanceof ApiError && query.state.error.status === 409 ? false : 3000,
    retry: (count, error) => count < 1 && !(error instanceof ApiError && error.status === 409),
  });
}

export function useSimState(pollWhenRunning = true, enabled = true) {
  const { ready, batchId } = useApiContext();
  return useQuery({
    queryKey: ["simState", batchId],
    queryFn: async ({ signal }) => {
      const snapshot = await api.simState(signal);
      if (!isSimulationSnapshot(snapshot) || snapshot.batch_id !== batchId) throw new Error("Waiting for the active batch simulation.");
      return snapshot;
    },
    retry: 1,
    enabled: ready && enabled,
    structuralSharing: (oldData, newData) => newestSimulationSnapshot(
      oldData as SimulationStateResponse | undefined,
      newData as SimulationStateResponse
    ),
    refetchInterval: (q) => simulationPollInterval(q.state.data?.status, !pollWhenRunning),
  });
}

export function useCustomerTokens(live = false) {
  const { ready, batchId } = useApiContext();
  return useQuery({ queryKey: ["customerTokens", batchId], queryFn: api.customerTokens, retry: 1,
    enabled: ready, refetchInterval: live ? 3_000 : false });
}

export function useDemoMode(live = false) {
  const { ready, batchId } = useApiContext();
  return useQuery({ queryKey: ["demoMode", batchId], queryFn: api.demoModeState, retry: 1,
    enabled: ready, refetchInterval: live ? 3_000 : false });
}

export function useBusinessRoi() {
  const { ready, batchId } = useApiContext();
  return useQuery({ queryKey: ["businessRoi", batchId], queryFn: api.businessRoiDefault, retry: 1, enabled: ready });
}

export function useGeoAnalytics(plan = "D", riderId = "all", minSampleSize = 3) {
  const { ready, batchId } = useApiContext();
  return useQuery({
    queryKey: ["geoAnalytics", plan, riderId, minSampleSize, batchId],
    queryFn: () => api.geoAnalytics(plan, riderId, minSampleSize),
    retry: 1,
    enabled: ready,
  });
}
