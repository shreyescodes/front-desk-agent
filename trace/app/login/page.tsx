import type { Metadata } from "next";
import SignIn from "./sign-in";

export const metadata: Metadata = { title: "Sign in · Front desk", robots: { index: false } };

export default function Page() {
  return <SignIn />;
}
