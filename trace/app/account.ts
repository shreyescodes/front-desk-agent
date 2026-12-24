// What the two dashboards say, and how they ask the back office. No React in here, so it can be tested on its own.
// Every appointment shown comes from the clinic's own system, asked when the page is opened (server/dashboards.py).

export type Role = "admin" | "patient";
export type Me = { role: Role; email: string; name: string };
export type Reply<T> = { ok: true; data: T } | { ok: false; status: number; detail: string };

export type Visit = { id: number; doctor: string; starts_at: string; ends_at: string };
export type Visits = { upcoming: Visit[]; past: Visit[] };
export type Line = { at: string; who: "agent" | "caller"; text: string };
export type MyCall = { id: string; started_at: string; ended_at: string | null; outcome: string | null; conversation: Line[] };
export type CallBack = { id: string; asked_at: string; done_at: string | null; doctor: string | null; starts_at: string | null };

export type Job = { id: string; call_id: string; text: string; updated_at: string; done_at: string | null; call_started: string | null };
export type Booked = {
  id: number;
  doctor: string;
  patient_id: number;
  first_name: string;
  last_name: string;
  starts_at: string;
  ends_at: string;
  booked_by: string;
};
export type AccountRow = {
  id: string;
  role: Role;
  email: string;
  patient_id: number | null;
  made_at: string;
  disabled_at: string | null;
  locked_until: string | null;
  last_signed_in: string | null;
};
export type Patient = {
  id: number;
  first_name: string;
  last_name: string;
  born: string;
  phone: string;
  account: AccountRow | null;
  invite_until: string | null;
};
export type Trail = { at: string; action: string; target: string; email: string | null; role: Role | null };
export type Alert = { key: string; at: string; text: string; sent_at: string | null };
export type Invite = { link: string; expires_at: string };

const GONE = "The back office is not answering. Check your connection, then try again.";

/** Asks the back office. Never throws: a reply that is not a yes carries the reason to show. */
export async function ask<T>(path: string, method = "GET", body?: unknown): Promise<Reply<T>> {
  try {
    const reply = await fetch(path, {
      method,
      cache: "no-store",
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await reply.json().catch(() => null);
    return reply.ok ? { ok: true, data: data as T } : { ok: false, status: reply.status, detail: why(reply.status, data) };
  } catch {
    return { ok: false, status: 0, detail: GONE };
  }
}

/** The reason in a refusal, in words. FastAPI sends a list when the form itself was wrong. */
export function why(status: number, data: unknown): string {
  const detail = (data as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return "Something in the form is missing or too long. Check it and try again.";
  if (status >= 500) return GONE;
  return "That did not work. Try again.";
}

export const homeFor = (role: Role) => (role === "admin" ? "/admin/" : "/patient/");

/** The token from an invite link. It is after the #, so it never reaches a server or its logs. */
export const tokenFrom = (hash: string) => decodeURIComponent(hash.replace(/^#/, "")).trim();

/** A whole link to give someone, from the path the back office returns. */
export const linkFor = (invite: Invite, origin: string) => origin.replace(/\/$/, "") + invite.link;

const CLINIC = "America/New_York";
const wall = new Intl.DateTimeFormat("en-US", { timeZone: CLINIC, weekday: "long", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });
const date = new Intl.DateTimeFormat("en-US", { timeZone: CLINIC, weekday: "long", month: "long", day: "numeric" });
const dated = new Intl.DateTimeFormat("en-US", { timeZone: CLINIC, month: "short", day: "numeric", year: "numeric" });
const hour = new Intl.DateTimeFormat("en-US", { timeZone: CLINIC, hour: "numeric", minute: "2-digit" });

/** Tuesday, January 12 at 10 AM, at the clinic, wherever the reader is. */
export const when = (at: string) => wall.format(new Date(at)).replace(":00", "");
export const day = (at: string) => date.format(new Date(at));
export const shortDay = (at: string) => dated.format(new Date(at));
export const time = (at: string) => hour.format(new Date(at)).replace(":00", "");

/** A birth date as the clinic keeps it (1987-02-14), read as a date and not as a moment in some time zone. */
export function born(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "long", day: "numeric", year: "numeric" }).format(Date.UTC(y, m - 1, d));
}

/** Only one that has not started yet. One that has is the front desk's to sort out, in person. */
export const canCancel = (v: Visit, now: Date) => +new Date(v.starts_at) > +now;

/** How a call ended, for the patient who made it. Whether they are booked is what the clinic holds, shown above. */
export function ended(call: MyCall, now: Date): string {
  if (!call.ended_at) return +now - +new Date(call.started_at) < 400_000 ? "On the phone now" : "The line went dead";
  const said: Record<string, string> = {
    booked: "An appointment was booked",
    unconfirmed: "The booking was not confirmed during the call. The front desk will call you",
    handed_off: "Passed to the front desk",
    broke_off: "The line went dead",
  };
  return said[call.outcome ?? ""] ?? "No appointment was made";
}

/** What the front desk was asked to do about a patient, in words for that patient. */
export function callBack(c: CallBack): string {
  const about = c.doctor && c.starts_at ? ` about ${c.doctor} on ${when(c.starts_at)}` : "";
  if (c.done_at) return `The front desk dealt with this${about} on ${day(c.done_at)}.`;
  return `The front desk will call you back${about}.`;
}

/** The schedule, a day at a time. */
export function byDay(booked: Booked[]): { day: string; visits: Booked[] }[] {
  const days: { day: string; visits: Booked[] }[] = [];
  for (const b of booked) {
    const d = day(b.starts_at);
    if (days.at(-1)?.day !== d) days.push({ day: d, visits: [] });
    days.at(-1)!.visits.push(b);
  }
  return days;
}

/** Where a patient's account stands, for the front desk's list. */
export function standing(p: Patient): { text: string; can: "invite" | "new link" } {
  if (p.account?.disabled_at) return { text: "Account turned off", can: "new link" };
  if (p.account) return { text: `Has an account (${p.account.email})`, can: "new link" };
  if (p.invite_until) return { text: `Invited, link works until ${shortDay(p.invite_until)}`, can: "new link" };
  return { text: "No account", can: "invite" };
}

export const BOOKED_BY: Record<string, string> = { agent: "by the agent", desk: "at the desk" };
