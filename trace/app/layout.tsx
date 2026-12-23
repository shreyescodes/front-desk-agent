import type { Metadata } from "next";
import type { ReactNode } from "react";
import "@fontsource-variable/libre-franklin";
import "./globals.css";

export const metadata: Metadata = {
  title: "What the caller was told, and what is true",
  description: "One call to the front desk agent: what was said, and what the clinic's own system holds.",
};

export default function Layout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
