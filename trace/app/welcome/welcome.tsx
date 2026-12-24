"use client";

import { useEffect, useState, type FormEvent } from "react";
import { ask, homeFor, tokenFrom, type Role } from "../account";
import { Problem } from "../kit";

type Invited = { role: Role; first_name: string };

export default function Welcome() {
  const [token, setToken] = useState("");
  const [invited, setInvited] = useState<Invited | string | null>(null); // a string: why the link does not work
  const [state, setState] = useState<{ busy?: boolean; problem?: string }>({});
  useEffect(() => {
    const found = tokenFrom(location.hash);
    setToken(found);
    if (!found) return setInvited("This page opens from the link the front desk sent you. Open that link again.");
    ask<Invited>("/api/auth/invite", "POST", { token: found }).then((r) => setInvited(r.ok ? r.data : r.detail));
  }, []);
  async function make(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    if (form.get("password") !== form.get("again")) return setState({ problem: "The two passwords are not the same." });
    setState({ busy: true });
    const r = await ask<{ role: Role }>("/api/auth/welcome", "POST", { token, email: form.get("email"), password: form.get("password") });
    if (r.ok) return location.replace(homeFor(r.data.role));
    setState({ problem: r.detail });
  }
  if (invited === null)
    return (
      <main className="slip">
        <p className="note">Looking at your link…</p>
      </main>
    );
  if (typeof invited === "string")
    return (
      <main className="slip">
        <h1>This link does not work</h1>
        <p>{invited}</p>
        <p className="note">
          If you already made an account, <a href="/login/">sign in</a>.
        </p>
      </main>
    );
  return (
    <main className="slip">
      <h1>{invited.first_name ? `Hello, ${invited.first_name}` : "Make your account"}</h1>
      <p>
        {invited.role === "admin"
          ? "Choose the email and password you will sign in to the front desk with."
          : "Choose the email and password you will sign in with. You will see your appointments at the clinic, your calls to the front desk, and any call-back you are waiting for."}
      </p>
      <form className="form" onSubmit={make}>
        <label>
          Email
          <input name="email" type="email" autoComplete="username" maxLength={254} required autoFocus />
        </label>
        <label>
          Password <span className="note">at least 10 characters. A few words together is easy to remember</span>
          <input name="password" type="password" autoComplete="new-password" minLength={10} maxLength={200} required />
        </label>
        <label>
          Password again
          <input name="again" type="password" autoComplete="new-password" required />
        </label>
        <Problem text={state.problem} />
        <button disabled={state.busy}>Make my account</button>
      </form>
      <p className="note">The link works once. If you lose your password, ask the front desk for a new link.</p>
    </main>
  );
}
