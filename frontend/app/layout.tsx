import type { Metadata } from "next";
import "./globals.css";
import "@/features/account/account.css";

export const metadata: Metadata = {
  title: "Roamora AI — Thoughtful travel starts here",
  description:
    "A calm, intelligent workspace for planning memorable journeys.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full">
        {children}
      </body>
    </html>
  );
}
