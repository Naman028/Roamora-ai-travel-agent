import type { Metadata } from "next";
import { connection } from "next/server";
import "./globals.css";
import "@/features/account/account.css";

export const metadata: Metadata = {
  title: "Roamora AI — Thoughtful travel starts here",
  description:
    "A calm, intelligent workspace for planning memorable journeys.",
};

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // Every page is made per request: its scripts carry the one-time nonce of proxy.ts.
  await connection();
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full">
        {children}
      </body>
    </html>
  );
}
