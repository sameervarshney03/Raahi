import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "@/components/Providers";
import { AppShell } from "@/components/AppShell";
import { PrivateAccessGate } from "@/components/PrivateAccessGate";

export const metadata: Metadata = {
  title: "Raahi · Last-Mile Delivery Optimisation",
  description:
    "Multi-region dispatch optimisation, shared-entrance consolidation, failure risk prediction, and auditable cost comparison.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="antialiased">
        <Providers>
          <PrivateAccessGate><AppShell>{children}</AppShell></PrivateAccessGate>
        </Providers>
      </body>
    </html>
  );
}
