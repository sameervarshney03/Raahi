"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { isSimulationSnapshot, newestSimulationSnapshot, simulationPollInterval } from "@/lib/simSnapshot";
import type { SimulationStateResponse } from "@/types/raahi";

export function useInvalidateAllRaahi() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries();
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

function useApiReady() { const health = useHealth(); return health.isSuccess && !health.isFetching && health.data?.status === "ok"; }

export function useScenarios() {
  const ready = useApiReady();
  return useQuery({ queryKey: ["scenarios"], queryFn: api.scenarios, retry: 1, enabled: ready });
}

export function usePlansCompare(baseline = "S1", retainPrevious = false) {
  const ready = useApiReady();
  return useQuery({
    queryKey: ["plansCompare", baseline],
    queryFn: () => api.comparePlans(baseline),
    placeholderData: retainPrevious ? previous => previous : undefined,
    retry: 1,
    enabled: ready,
  });
}

export function useRouteGeometry(plan = "D") {
  const ready = useApiReady();
  return useQuery({
    queryKey: ["routeGeometry", plan],
    queryFn: () => api.routeGeometry(plan),
    retry: 1,
    enabled: ready,
  });
}

export function useRiderAssignments(plan = "D", riderId = "all") {
  const ready = useApiReady();
  return useQuery({
    queryKey: ["riderAssignments", plan, riderId],
    queryFn: () => api.riderAssignments(plan, riderId),
    retry: 1,
    enabled: ready,
  });
}

export function useConsolidation(plan = "D") {
  const ready = useApiReady();
  return useQuery({
    queryKey: ["consolidation", plan],
    queryFn: () => api.consolidation(plan),
    retry: 1,
    enabled: ready,
  });
}

export function useRiskPredictions(plan = "D") {
  const ready = useApiReady();
  return useQuery({
    queryKey: ["riskPredictions", plan],
    queryFn: () => api.riskPredictions(plan),
    retry: 1,
    enabled: ready,
  });
}

export function useCostBreakdown(plan = "D") {
  const ready = useApiReady();
  return useQuery({
    queryKey: ["costBreakdown", plan],
    queryFn: () => api.costBreakdown(plan),
    retry: 1,
    enabled: ready,
  });
}

export function useSnapshots() {
  const ready = useApiReady();
  return useQuery({ queryKey: ["snapshots"], queryFn: api.snapshots, retry: 1, enabled: ready });
}

export function useRiderOutcomes() {
  const ready = useApiReady();
  return useQuery({ queryKey: ["riderOutcomes"], queryFn: api.riderOutcomes, retry: 1, enabled: ready });
}

export function useBenchmarks() {
  const ready = useApiReady();
  return useQuery({ queryKey: ["benchmarks"], queryFn: api.benchmarks, retry: 1, enabled: ready });
}

export function useSimState(pollWhenRunning = true) {
  const ready = useApiReady();
  return useQuery({
    queryKey: ["simState"],
    queryFn: async ({ signal }) => {
      const snapshot = await api.simState(signal);
      if (!isSimulationSnapshot(snapshot)) throw new Error("Invalid simulation snapshot.");
      return snapshot;
    },
    retry: 1,
    enabled: ready,
    structuralSharing: (oldData, newData) => newestSimulationSnapshot(
      oldData as SimulationStateResponse | undefined,
      newData as SimulationStateResponse
    ),
    refetchInterval: (q) => simulationPollInterval(q.state.data?.status, !pollWhenRunning),
  });
}

export function useCustomerTokens(live = false) {
  const ready = useApiReady();
  return useQuery({ queryKey: ["customerTokens"], queryFn: api.customerTokens, retry: 1,
    enabled: ready, refetchInterval: live ? 3_000 : false });
}

export function useDemoMode(live = false) {
  const ready = useApiReady();
  return useQuery({ queryKey: ["demoMode"], queryFn: api.demoModeState, retry: 1,
    enabled: ready, refetchInterval: live ? 3_000 : false });
}

export function useBusinessRoi() {
  const ready = useApiReady();
  return useQuery({ queryKey: ["businessRoi"], queryFn: api.businessRoiDefault, retry: 1, enabled: ready });
}

export function useGeoAnalytics(plan = "D", riderId = "all", minSampleSize = 3) {
  const ready = useApiReady();
  return useQuery({
    queryKey: ["geoAnalytics", plan, riderId, minSampleSize],
    queryFn: () => api.geoAnalytics(plan, riderId, minSampleSize),
    retry: 1,
    enabled: ready,
  });
}
