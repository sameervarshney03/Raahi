import type { NextConfig } from "next";

if (process.env.NODE_ENV === "production") {
  const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL;
  if (!apiBase) {
    throw new Error("NEXT_PUBLIC_API_BASE_URL is required for Vercel builds.");
  }
  const parsed = new URL(apiBase);
  const localDemo = process.env.RAAHI_LOCAL_DEMO_BUILD === "1" && process.env.VERCEL !== "1" &&
    parsed.origin === "http://127.0.0.1:8000" &&
    parsed.pathname === "/" && !parsed.username && !parsed.password && !parsed.search && !parsed.hash;
  if (!localDemo && (
    parsed.protocol !== "https:" ||
    !parsed.hostname ||
    ["localhost", "127.0.0.1", "[::1]"].includes(parsed.hostname) ||
    parsed.username ||
    parsed.password ||
    parsed.pathname !== "/" ||
    parsed.search ||
    parsed.hash
  )) {
    throw new Error("NEXT_PUBLIC_API_BASE_URL must be an HTTPS origin without a path.");
  }
}

const nextConfig: NextConfig = {
  reactStrictMode: true,
  ...(process.env.NEXT_PUBLIC_RAAHI_OFFLINE_MAP === "1" ? { devIndicators: false as const } : {}),
  distDir: process.env.NEXT_DIST_DIR || ".next",
};

export default nextConfig;
