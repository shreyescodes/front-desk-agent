import type { Metadata } from "next";
import Mine from "./mine";

export const metadata: Metadata = { title: "Your appointments · Front desk", robots: { index: false } };

export default function Page() {
  return <Mine />;
}
