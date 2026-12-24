import type { Metadata } from "next";
import Welcome from "./welcome";

export const metadata: Metadata = { title: "Make your account · Front desk", robots: { index: false }, referrer: "no-referrer" };

export default function Page() {
  return <Welcome />;
}
