import type { Metadata } from "next";
import Desk from "./desk";

export const metadata: Metadata = { title: "Front desk", robots: { index: false }, referrer: "no-referrer" };

export default function Page() {
  return <Desk />;
}
