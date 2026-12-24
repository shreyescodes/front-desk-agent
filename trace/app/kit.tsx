"use client";

// What the sign-in pages and both dashboards share: who is signed in, the top of the page, and changing a password.

import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { ask, homeFor, type Me, type Reply, type Role } from "./account";

/** Who is signed in. Somebody who is not goes to the sign-in page, and somebody on the wrong dashboard to theirs. */
export function useMe(role: Role): Me | null {
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => {
    ask<Me>("/api/auth/me").then((r) => {
      if (!r.ok) return location.replace("/login/");
      if (r.data.role !== role) return location.replace(homeFor(r.data.role));
      setMe(r.data);
    });
  }, [role]);
  return me;
}

/** Asks once when shown, and again when told to. undefined: still asking. */
export function useAsk<T>(path: string | null): [Reply<T> | undefined, () => void] {
  const [reply, setReply] = useState<{ path: string; reply: Reply<T> }>();
  const [asked, setAsked] = useState(0);
  useEffect(() => {
    if (!path) return;
    let stop = false;
    ask<T>(path).then((r) => {
      if (stop) return;
      if (!r.ok && r.status === 401) return location.replace("/login/");
      setReply({ path, reply: r });
    });
    return () => {
      stop = true;
    };
  }, [path, asked]);
  const again = useCallback(() => setAsked((n) => n + 1), []);
  return [reply && reply.path === path ? reply.reply : undefined, again];
}

async function signOut() {
  await ask("/api/auth/sign-out", "POST");
  location.replace("/login/");
}

export function Top({ me, children }: { me: Me; children?: ReactNode }) {
  return (
    <header className="top">
      <div>
        <p className="note">{me.role === "admin" ? "Front desk" : "Your clinic account"}</p>
        <p className="who">{me.name || me.email}</p>
        <p className="note">Times are the clinic’s, in New York.</p>
      </div>
      {children}
      <button className="plain" onClick={signOut}>
        Sign out
      </button>
    </header>
  );
}

export function Problem({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  return (
    <p className="problem" role="alert">
      {text}
    </p>
  );
}

export function Waiting<T>({ reply, children }: { reply: Reply<T> | undefined; children: (data: T) => ReactNode }) {
  if (!reply) return <p className="note">Looking…</p>;
  if (!reply.ok) return <Problem text={reply.detail} />;
  return <>{children(reply.data)}</>;
}

export function NewPassword({ email }: { email: string }) {
  const [state, setState] = useState<{ busy?: boolean; problem?: string; done?: boolean }>({});
  async function change(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const [old, fresh, again] = ["old", "new", "again"].map((k) => String(form.get(k) ?? ""));
    if (fresh !== again) return setState({ problem: "The two new passwords are not the same." });
    setState({ busy: true });
    const r = await ask("/api/auth/password", "POST", { old, new: fresh });
    setState(r.ok ? { done: true } : { problem: r.detail });
    if (r.ok) (e.target as HTMLFormElement).reset();
  }
  return (
    <form className="form" onSubmit={change}>
      <input type="email" name="username" autoComplete="username" value={email} readOnly hidden />
      <label>
        Current password
        <input name="old" type="password" autoComplete="current-password" required />
      </label>
      <label>
        New password <span className="note">at least 10 characters</span>
        <input name="new" type="password" autoComplete="new-password" minLength={10} maxLength={200} required />
      </label>
      <label>
        New password again
        <input name="again" type="password" autoComplete="new-password" required />
      </label>
      <Problem text={state.problem} />
      {state.done && <p role="status">Changed. Anywhere else you were signed in has been signed out.</p>}
      <button disabled={state.busy}>Change password</button>
    </form>
  );
}

/** A button that asks "are you sure?" in place, before doing something that cannot be undone. */
export function Sure({ label, sure, doing, onYes }: { label: string; sure: string; doing: boolean; onYes: () => void }) {
  const [asking, setAsking] = useState(false);
  if (!asking)
    return (
      <button className="small" onClick={() => setAsking(true)} disabled={doing}>
        {label}
      </button>
    );
  return (
    <span className="sure">
      {sure}{" "}
      <button className="small" onClick={() => (setAsking(false), onYes())}>
        Yes
      </button>{" "}
      <button className="small plain" onClick={() => setAsking(false)}>
        No
      </button>
    </span>
  );
}
