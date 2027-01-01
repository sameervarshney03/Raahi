"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  LayoutDashboard,
  MapPin,
  Package,
  ShieldAlert,
  Layers,
  Calculator,
  Smartphone,
  BarChart3,
  Radio,
  TrendingUp,
  Menu,
  X,
  RefreshCw,
  AlertTriangle,
  WifiOff,
  Github,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { useHealth, useInvalidateAllRaahi, useScenarios } from "@/hooks/useRaahi";
import { useQuery } from "@tanstack/react-query";
import { useRefreshBatchRaahi } from "@/hooks/useRaahi";
import { API_BASE, api } from "@/lib/api";
import { Badge, Button } from "@/components/ui/primitives";

const NAV_ITEMS = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/routes", label: "Route Planner", icon: MapPin },
  { href: "/live", label: "Live Operations", icon: Radio },
  { href: "/orders", label: "Orders", icon: Package },
  { href: "/risk", label: "Failure Prediction", icon: ShieldAlert },
  { href: "/consolidation", label: "Consolidation", icon: Layers },
  { advanced: true, href: "/alternatives", label: "Delivery Alternatives", icon: MapPin },
  { href: "/simulator", label: "Cost Simulator", icon: Calculator },
  { href: "/business", label: "Business Impact", icon: TrendingUp },
  { href: "/rider", label: "Rider View", icon: Smartphone },
  { advanced: true, href: "/gps/dispatcher", label: "Real Rider GPS", icon: MapPin },
  { href: "/analytics", label: "Research Analytics", icon: BarChart3 },
  { advanced: true, href: "/benchmarks", label: "Benchmarks & ML", icon: BarChart3 },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const isStandaloneRoute = pathname?.startsWith("/customer") || pathname?.startsWith("/rider/gps") || pathname?.startsWith("/gps/");
  const { data: health, isError: apiError, isPending: healthPending, isFetching: healthFetching, error: healthError, refetch: retryHealth } = useHealth();
  const { data: scenarios } = useScenarios();
  const invalidate = useInvalidateAllRaahi();
  const refreshBatch = useRefreshBatchRaahi();
  const {data: regionList} = useQuery({queryKey: ["regions"], queryFn: api.regions, enabled: !!health});
  const [regionError, setRegionError] = useState("");
  const [switching, setSwitching] = useState(false);
  const activeRegion = health?.region?.id ?? "bengaluru";
  const switchRegion = async (id: string) => {
    if (id === activeRegion || switching) return;
    if (!window.confirm("Load a new planning scenario? Current unsaved changes will not carry over.")) return;
    setSwitching(true);
    setRegionError("");
    try {
      await api.loadRegion(id);
      await refreshBatch();
    } catch (err) {
      setRegionError(err instanceof Error ? err.message : "Unable to load regional scenario.");
    } finally { setSwitching(false); }
  };

  useEffect(() => {
    const checkAfterFailure = () => { if (!healthFetching) void retryHealth(); };
    window.addEventListener("raahi-api-unavailable", checkAfterFailure);
    return () => window.removeEventListener("raahi-api-unavailable", checkAfterFailure);
  }, [healthFetching, retryHealth]);

  if (isStandaloneRoute) {
    return <>{children}</>;
  }

  const handleQuickReplan = async () => {
    setBusy(true);
    try {
      await api.replan(true);
      await invalidate();
    } finally {
      setBusy(false);
    }
  };

  const isCustomDataset =
    health?.dataset_kind === "custom" || scenarios?.active_meta.source_label === "csv_upload";
  const city = health?.region?.city ?? "Bengaluru";
  const tz = health?.region?.timezone ?? "Asia/Kolkata";
  const origin = isCustomDataset ? "Custom CSV" : health?.region?.kind === "amazon_augmented" ? "Amazon augmented" : health?.region?.kind === "synthetic_inspired" ? "Amazon-informed synthetic" : "Synthetic";
  const activeOrderCount = health?.order_count;
  const datasetBadgeText = activeOrderCount == null ? "Loading dataset..." : `${origin} · ${activeOrderCount} orders · ${tz}`;

  const visibleItems = NAV_ITEMS.filter(item => item.href !== "/gps/dispatcher" || (health?.gps_available && isCustomDataset));
  const renderNavigation = (mobile = false) => {
    const renderLink = (item: typeof NAV_ITEMS[number]) => {
      const active = pathname === item.href;
      const Icon = item.icon;
      return (
        <Link key={item.href} href={item.href} aria-current={active ? "page" : undefined}
          onClick={mobile ? () => setMobileOpen(false) : undefined}
          className={cn("flex items-center gap-2.5 rounded-md px-3 py-2 text-sm font-medium transition-colors",
            active ? "bg-teal-700 text-white" : "text-slate-300 hover:bg-slate-800/70 hover:text-white")}>
          <Icon className="h-4 w-4 shrink-0" />
          <span>{item.label}</span>
        </Link>
      );
    };
    const advanced = visibleItems.filter(item => item.advanced);
    return <>
      {visibleItems.filter(item => !item.advanced).map(renderLink)}
      <details open={advanced.some(item => item.href === pathname) || undefined} className="mt-3 border-t border-slate-700 pt-2">
        <summary className="cursor-pointer rounded-md px-3 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800">Advanced tools</summary>
        <div className="pt-1 space-y-0.5">{advanced.map(renderLink)}</div>
      </details>
    </>;
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex">
      {/* Desktop Deep Navy Sidebar */}
      <aside className="hidden lg:flex lg:w-60 lg:flex-col lg:fixed lg:inset-y-0 bg-[#0B1F3A] text-slate-100 border-r border-slate-800 z-30">
        <div className="flex h-14 items-center gap-2.5 px-4 border-b border-slate-800/80">
          <div className="h-7 w-7 rounded-md bg-teal-600 flex items-center justify-center font-bold text-white text-sm">
            R
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight text-white">Raahi Dispatch</div>
            <div className="text-[11px] text-slate-400">
              {city} · {origin}
            </div>
          </div>
        </div>

        <nav className="flex-1 space-y-0.5 px-2.5 py-3 overflow-y-auto">
          {renderNavigation()}
        </nav>

        <div className="border-t border-slate-800/80 p-3 text-xs text-slate-400 space-y-1.5">
          <div className="flex items-center justify-between">
            <span>Plan version</span>
            <span className="text-slate-200 font-medium">
              v{scenarios?.snapshot_version ?? 1}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span>Routing</span>
            <span className="text-slate-200 font-medium truncate max-w-[125px]">
              {health?.routing_mode === "osrm_live"
                ? "Live · OSRM Road"
                : health?.routing_mode === "osrm_cached"
                ? "Cached · OSRM Road"
                : health?.fallback_used
                ? "Fallback · Offline"
                : "Offline Estimated"}
            </span>
          </div>
          <div className="text-[11px] text-slate-500 pt-1">
            {isCustomDataset
              ? "INR assumptions; local schedule. Temporary session CSV."
              : "Simulation costs in INR; schedule in local time."}
          </div>
        </div>
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div
            className="fixed inset-0 bg-slate-950/50"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative w-64 max-w-full bg-[#0B1F3A] text-slate-100 flex flex-col z-10">
            <div className="flex h-14 items-center justify-between px-4 border-b border-slate-800">
              <span className="text-sm font-semibold text-white">Raahi Dispatch</span>
              <button
                type="button"
                aria-label="Close navigation"
                onClick={() => setMobileOpen(false)}
                className="p-1 text-slate-300 hover:text-white"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <nav className="flex-1 space-y-1 p-3 overflow-y-auto">
              {renderNavigation(true)}
            </nav>
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex-1 lg:pl-60 flex flex-col min-w-0">
        <header className="min-h-14 py-2 bg-white border-b border-slate-200 px-4 lg:px-6 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <button
              type="button"
              aria-label="Open navigation"
              onClick={() => setMobileOpen(true)}
              className="lg:hidden p-1.5 rounded-md border border-slate-200 text-slate-700 hover:bg-slate-50"
            >
              <Menu className="h-4 w-4" />
            </button>
            <div className="min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-sm font-semibold text-slate-900 truncate">
                  {scenarios?.active_meta.batch_name ?? "Dispatch hub"}
                </span>
                <Badge
                  variant={isCustomDataset ? "amber" : "teal"}
                  data-testid="dataset-badge"
                >
                  {datasetBadgeText}
                </Badge>
                {health?.routing_mode === "osrm_live" && (
                  <Badge variant="teal">Real-Road Live · OSRM</Badge>
                )}
                {health?.routing_mode === "osrm_cached" && (
                  <Badge variant="teal">Cached Road · OSRM</Badge>
                )}
                {health?.fallback_used && (
                  <Badge variant="amber">
                    <WifiOff className="h-3 w-3" /> OSRM Fallback Active · Estimated
                  </Badge>
                )}
                {health?.routing_provider === "offline_haversine" && (
                  <Badge variant="neutral">Estimated Distances · Offline</Badge>
                )}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <label className="text-xs font-medium text-slate-700">
              Scenario
              <select aria-label="Planning scenario" value={activeRegion} disabled={switching || busy || !regionList}
                onChange={e => void switchRegion(e.target.value)}
                className="ml-1 max-w-[120px] sm:max-w-40 rounded-md border border-slate-300 bg-white px-2 py-1.5 text-xs">
                {(regionList?.regions ?? [{id: activeRegion, city, available: true}]).map(r =>
                  <option key={r.id} value={r.id} disabled={!r.available}>{r.city}{!r.available ? " (data not configured)" : ""}</option>)}
              </select>
            </label>
            {scenarios?.stale_plans && (
              <Button
                size="sm"
                variant="primary"
                onClick={handleQuickReplan}
                disabled={busy}
              >
                <RefreshCw className={cn("h-3.5 w-3.5", busy && "animate-spin")} />
                Replan Stale Settings
              </Button>
            )}
            <Link
              href="/rider"
              className="hidden sm:inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <Smartphone className="h-3.5 w-3.5" />
              Rider Manifest
            </Link>
            <a
              href="https://github.com/sameervarshney03/Raahi"
              target="_blank"
              rel="noopener noreferrer"
              aria-label="View Raahi source code on GitHub"
              title="View source code"
              className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-600 hover:border-teal-300 hover:text-teal-700"
            >
              <Github className="h-4 w-4" />
            </a>
          </div>
        </header>
        {regionError && <div role="alert" className="bg-red-50 p-3 text-sm text-red-800">{regionError}</div>}
        {switching && <div role="status" className="bg-teal-50 p-3 text-sm text-teal-900">Optimising the selected regional scenario. Please wait…</div>}
        {health?.region?.notice && <div className="border-b bg-amber-50 px-4 py-2 text-xs text-amber-900">{health.region.notice} Schedule timezone: {tz}.</div>}

        {(healthPending || apiError) && (
          <div className="mx-4 lg:mx-6 mt-4 rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900 flex flex-wrap items-center gap-2">
            {apiError ? <AlertTriangle className="h-4 w-4 shrink-0" /> : <RefreshCw className="h-4 w-4 shrink-0 animate-spin" />}
            <span className="flex-1 min-w-[180px]">
              {apiError && !healthFetching ? `The Raahi API is unavailable. ${healthError?.message ?? "It may be waking after an idle period."}` : "Connecting to Raahi and loading the active dataset…"}
              <span className="sr-only"> API: {API_BASE}</span>
            </span>
            {apiError && <Button size="sm" variant="outline" disabled={healthFetching} onClick={() => void retryHealth()}>Retry connection</Button>}
          </div>
        )}

        {scenarios?.stale_plans && (
          <div className="mx-4 lg:mx-6 mt-3 rounded-md border border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-900 flex items-center justify-between gap-2">
            <span>
              Scenario settings were modified after snapshot v{scenarios.snapshot_version}. Recompute routes to reflect updated parameters.
            </span>
            <Button size="sm" variant="outline" onClick={handleQuickReplan} disabled={busy}>
              Recompute Now
            </Button>
          </div>
        )}

        <main className="flex-1 p-4 lg:p-6 max-w-[1440px] w-full mx-auto">
          {switching ? <p className="text-sm text-slate-600">Loading scenario…</p> : <React.Fragment key={health?.active_batch_id}>{children}</React.Fragment>}
        </main>
        <footer className="border-t border-slate-200 bg-white px-4 py-5 lg:px-6 text-slate-500">
          <div className="mx-auto max-w-[1440px] flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between text-xs">
            <span>© 2026 Raahi — Last-Mile Delivery Optimisation</span>
            <a href="https://github.com/sameervarshney03/Raahi" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 font-medium hover:text-teal-700">
              <Github className="h-3.5 w-3.5" /> View Source Code ↗
            </a>
          </div>
          <p className="mx-auto max-w-[1440px] mt-2 text-[11px] leading-relaxed text-slate-400">
            Built by Sameer Varshney, Gaurav Purohit and Vemula Satya Thadhagath · NIT Hamirpur
          </p>
        </footer>
      </div>
    </div>
  );
}
