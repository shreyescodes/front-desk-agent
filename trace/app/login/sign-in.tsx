"use client";

import { useEffect, useState, type FormEvent } from "react";
import { ask, homeFor, type Me, type Role } from "../account";
import { Problem } from "../kit";

export default function SignIn() {
  const [state, setState] = useState<{ busy?: boolean; problem?: string }>({});
  useEffect(() => {
    ask<Me>("/api/auth/me").then((r) => r.ok && location.replace(homeFor(r.data.role)));
  }, []);
  async function signIn(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setState({ busy: true });
    const r = await ask<{ role: Role }>("/api/auth/sign-in", "POST", { email: form.get("email"), password: form.get("password") });
    if (r.ok) return location.replace(homeFor(r.data.role));
    setState({ problem: r.detail });
  }
  return (
    <main className="slip">
      <h1>Sign in</h1>
      <form className="form" onSubmit={signIn}>
        <label>
          Email
          <input name="email" type="email" autoComplete="username" maxLength={254} required autoFocus />
        </label>
        <label>
          Password
          <input name="password" type="password" autoComplete="current-password" maxLength={200} required />
        </label>
        <Problem text={state.problem} />
        <button disabled={state.busy}>Sign in</button>
      </form>
      <p className="note">
        Front desk: somebody who has an account can invite you. The first account is made where this is installed, with
        make admin.
      </p>
      <p className="note">
        Patients: the front desk sends you a link to make your account. If you forgot your password, ask them for a new
        link.
      </p>
    </main>
  );
}
