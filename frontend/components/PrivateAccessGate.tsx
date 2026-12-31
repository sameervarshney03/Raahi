"use client";

import React, { useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type PrivateSession } from "@/lib/api";
import { Button, Card, CardContent } from "@/components/ui/primitives";

const key = ["private-auth"];

function RiderManifest({ session, signOut }: { session: PrivateSession; signOut: () => void }) {
  const query = useQuery({ queryKey: ["private-manifest", session.rider_id], queryFn: api.privateManifest, retry: false, refetchInterval: 15_000 });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [reason, setReason] = useState("Customer unavailable");
  const manifest = query.data;
  const rider = manifest?.riders[0];
  const report = async (orderId: string, status: "delivered" | "failed") => {
    if (!manifest || busy) return;
    setBusy(true);
    setMessage("");
    try {
      const result = await api.privateOutcome({
        batch_id: manifest.batch_id, snapshot_id: manifest.snapshot_id,
        order_id: orderId, status, failure_reason: status === "failed" ? reason : "",
      });
      setMessage(result.message);
      await query.refetch();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Outcome could not be recorded.");
      await query.refetch();
    } finally { setBusy(false); }
  };
  return <main className="mx-auto max-w-2xl space-y-4 p-4">
    <div className="flex items-center justify-between gap-3">
      <div><h1 className="text-xl font-semibold">Rider {session.rider_id}</h1><p className="text-sm text-slate-500">Your assigned deliveries only</p></div>
      <Button variant="outline" onClick={signOut}>Sign out</Button>
    </div>
    <div className="flex justify-between gap-3">
      <Button variant="outline" onClick={() => void query.refetch()} disabled={query.isFetching}>Refresh assignments</Button>
      <label className="text-sm">Failure reason <select className="ml-2 rounded border border-slate-300 p-2" value={reason} onChange={e => setReason(e.target.value)}>
        <option>Customer unavailable</option><option>Payment unavailable</option><option>Address unclear</option><option>Entry denied</option>
      </select></label>
    </div>
    {message && <p role="status" className="rounded bg-slate-100 p-3 text-sm">{message}</p>}
    {query.isPending && <p>Loading your assignments…</p>}
    {query.isError && <p role="alert" className="text-red-700">{query.error.message}</p>}
    {!query.isError && manifest && (!rider || !rider.stops.length) && <p>No assigned stops in the current plan.</p>}
    {!query.isError && rider?.stops.map(stop => <Card key={stop.visit_id}><CardContent>
      <h2 className="font-semibold">Stop {stop.sequence} · {stop.entrance_id}</h2>
      <p className="text-sm text-slate-500">{stop.service_start_ist}–{stop.service_end_ist} local time</p>
      {stop.parcels.map(parcel => {
        const closed = parcel.delivery_status === "delivered" || parcel.attempts.length >= 2;
        return <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3" key={parcel.order_id}>
          <span className="text-sm font-medium">{parcel.order_id} · {parcel.delivery_status}</span>
          <div className="flex gap-2">
            <Button size="sm" disabled={closed || busy || query.isFetching} onClick={() => void report(parcel.order_id, "delivered")}>Delivered</Button>
            <Button size="sm" variant="outline" disabled={closed || busy || query.isFetching} onClick={() => void report(parcel.order_id, "failed")}>Failed</Button>
          </div>
        </div>;
      })}
    </CardContent></Card>)}
  </main>;
}

export function PrivateAccessGate({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const client = useQueryClient();
  const gpsStandalone = pathname === "/rider/gps" || pathname === "/gps/dispatcher";
  const query = useQuery({ queryKey: key, queryFn: api.privateSession, retry: false, refetchInterval: 30_000, refetchOnWindowFocus: true, enabled: !gpsStandalone });
  const [token, setToken] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const lastRole = useRef<string | null>(null);
  const role = query.data?.role ?? null;
  useEffect(() => {
    if (lastRole.current !== role) {
      client.removeQueries({ predicate: q => q.queryKey[0] !== key[0] });
      lastRole.current = role;
    }
  }, [role, client]);
  useEffect(() => {
    const refresh = () => void client.invalidateQueries({ queryKey: key });
    window.addEventListener("raahi-private-session-required", refresh);
    return () => window.removeEventListener("raahi-private-session-required", refresh);
  }, [client]);
  const replace = async (session: PrivateSession) => {
    await client.cancelQueries({ queryKey: key });
    client.removeQueries({ predicate: q => q.queryKey[0] !== key[0] });
    client.setQueryData(key, session);
  };
  const signOut = async () => {
    setError("");
    setBusy(true);
    try { await replace(await api.privateSignOut()); }
    catch (e) { setError(e instanceof Error ? e.message : "Sign-out failed. Retry."); }
    finally { setBusy(false); }
  };
  if (gpsStandalone) return <>{children}</>;
  if (query.isPending) return <p className="p-6 text-sm">Checking workspace access…</p>;
  if (query.isError || !query.data) return <main className="mx-auto max-w-md space-y-3 p-6">
    <h1 className="text-lg font-semibold">Unable to check workspace access</h1>
    <p className="text-sm text-slate-600">Confirm the backend is available and retry.</p>
    <Button onClick={() => void query.refetch()}>Retry connection</Button>
  </main>;
  if (!query.data.enabled) return <>{children}</>;
  if (role === "rider") return <>{error && <p role="alert" className="p-3 text-red-700">{error}</p>}<RiderManifest session={query.data} signOut={() => void signOut()} /></>;
  if (role === "dispatcher") return <>
    <div className="fixed bottom-3 right-3 z-50 flex flex-col items-end gap-1">
      {error && <p role="alert" className="rounded bg-white p-2 text-sm text-red-700">{error}</p>}
      <Button variant="outline" className="bg-white shadow" disabled={busy} onClick={() => void signOut()}>Dispatcher · Sign out</Button>
    </div>{children}</>;
  return <main className="flex min-h-screen items-center justify-center bg-slate-100 p-4">
    <Card className="w-full max-w-sm"><CardContent className="space-y-4">
      <h1 className="text-xl font-semibold">Raahi private workspace</h1>
      <p className="text-sm text-slate-600">Enter your assigned access token. Your role is determined by the server.</p>
      <form className="space-y-3" onSubmit={async e => {
        e.preventDefault(); setBusy(true); setError("");
        try { await replace(await api.privateSignIn(token)); }
        catch (err) { setError(err instanceof Error ? err.message : "Sign-in failed."); }
        finally { setToken(""); setBusy(false); }
      }}>
        <label className="block text-sm font-medium">Access token<input type="password" autoComplete="off" required value={token} onChange={e => setToken(e.target.value)} className="mt-1 w-full rounded border border-slate-300 p-2" /></label>
        {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
        <Button type="submit" className="w-full" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
      </form>
    </CardContent></Card>
  </main>;
}
