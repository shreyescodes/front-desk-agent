// Turns what the back office sends into what the page says. No React in here, so it can be tested on its own.

export type Event = { id: number; at: string; kind: string; data: Record<string, any> };
export type Appointment = { doctor: string; doctor_id: number; starts_at: string; created_at: string; booked_by: string };
export type Attempt = {
  id: string;
  doctor_id: number;
  doctor_name: string;
  starts_at: string;
  sent_at: string;
  state: "SENT" | "BOOKED" | "TAKEN" | "REFUSED" | "UNKNOWN" | "NOT_BOOKED";
  clinic_has: Appointment[] | null; // null: the clinic's system did not answer
};
export type Task = { id: string; text: string; updated_at: string; done_at: string | null };
type Any = { id: string; started_at: string; ended_at: string | null; outcome: string | null; mine: boolean | null; shown: boolean };
export type Listed = Any & { attempt: string | null };
export type Call = Any & {
  cost_usd: number | null;
  events: Event[];
  attempts: Attempt[];
  tasks: Task[];
};

export type Verdict = { headline: string; lie?: boolean };

/** The last thing the caller was told about a booking, and whether they heard it to the end. */
export function told(call: Call): { line: string; text: string; heard: boolean } | null {
  const said = call.events.findLastIndex((e) => e.kind === "agent" && ["booked", "unconfirmed", "taken"].includes(e.data.line));
  if (said < 0) return null;
  const { line, text } = call.events[said].data;
  return { line, text, heard: call.events.slice(said).some((e) => e.kind === "heard" && e.data.line === line) };
}

/** What the clinic's system has for the last thing we asked it to book. undefined: it did not answer. */
export function clinicHas(call: Call): Appointment | null | undefined {
  const last = call.attempts.at(-1);
  if (!last) return null;
  if (!last.clinic_has) return undefined;
  const same = (a: Appointment) => a.doctor_id === last.doctor_id && +new Date(a.starts_at) === +new Date(last.starts_at);
  return last.clinic_has.find(same) ?? null;
}

/** The whole point of the page, in one or two sentences: does what they were told match what is true? */
export function verdict(call: Call): Verdict {
  const heard = told(call);
  const has = clinicHas(call);
  const last = call.attempts.at(-1);
  const finished = call.tasks.length > 0 && call.tasks.every((t) => t.done_at);
  const calling = finished ? "and the front desk has dealt with it" : "so the front desk has to call";
  if (last && has === undefined) return { headline: "The clinic's system is not answering, so nobody knows yet." };
  if (heard?.line === "booked") {
    if (!has) return { headline: "The caller was told they are booked. The clinic has nothing. This must never happen.", lie: true };
    if (!heard.heard && call.ended_at) return { headline: `It is booked, but the caller left before hearing it, ${calling}.` };
    return { headline: "The caller was told they are booked. The clinic's system agrees." };
  }
  if (heard?.line === "unconfirmed") {
    if (has) return { headline: `The caller was told it is not confirmed. The clinic has booked it since, ${calling}.` };
    if (last?.state === "NOT_BOOKED") return { headline: `The caller was told it is not confirmed. It never was, ${calling}.` };
    return { headline: "The caller was told it is not confirmed. The clinic has nothing yet, and we are still looking." };
  }
  if (call.outcome === "broke_off" && !has) return { headline: `The line went dead in the middle of the call, ${calling}.` };
  if (last?.state === "SENT") return { headline: "We have asked the clinic and it has not answered. The caller has been promised nothing." };
  if (last && last.state !== "TAKEN" && has) return { headline: `It is booked, but the caller left before hearing it, ${calling}.` };
  if (!call.ended_at) return { headline: "On the phone now. The caller has been promised nothing yet." };
  if (heard?.line === "taken") return { headline: "The caller was told the time had gone. The clinic booked nothing for them." };
  if (call.outcome === "handed_off") return { headline: "Nothing was booked. The caller was passed to the front desk." };
  if (call.outcome === "left") return { headline: "Nothing was booked, and the caller knows it." };
  return { headline: "The call ended before anything was booked." };
}

export type Numbers = {
  calls: number;
  booked: number;
  handed_off: number;
  agreed: number;
  lies: number;
  dollars: number | null;
  replies: number;
  half: number | null; // seconds within which half of the replies began
  most: number | null; // and 95 in 100
};

/** The last week, in sentences. Only what has been measured is mentioned. */
export function week(n: Numbers): string[] {
  const out = [`${n.calls} ${n.calls === 1 ? "call" : "calls"}: ${n.booked} booked, ${n.handed_off} passed to the front desk.`];
  if (n.agreed + n.lies) out.push(`Told they are booked, and checked with the clinic: ${n.agreed + n.lies}. The clinic disagreed: ${n.lies}.`);
  if (n.replies && n.half !== null && n.most !== null) out.push(`Half of the replies began within ${n.half.toFixed(1)}\u00a0s, and 95 in 100 within ${n.most.toFixed(1)}\u00a0s.`);
  if (n.dollars) out.push(`A call costs $${n.dollars < 0.095 ? n.dollars.toFixed(3) : n.dollars.toFixed(2)} on average.`);
  return out;
}

const CLINIC = "America/New_York";
const wall = new Intl.DateTimeFormat("en-US", { timeZone: CLINIC, weekday: "long", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });
export const visit = (at: string) => wall.format(new Date(at)).replace(":00", "");
export const clock = (at: string, seconds = false) =>
  new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", ...(seconds && { second: "2-digit" }) });

/** What the model understood, as a person would say it. */
export function understood(tool: string, args: Record<string, any> | string): string {
  const a = typeof args === "string" ? {} : args;
  const day = (d: string) => new Date(`${d}T12:00`).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
  switch (tool) {
    case "identify_patient":
      return typeof args === "string" ? "who they are" : `they are ${a.full_name ?? "somebody"}, born ${a.date_of_birth ?? "on a day not given yet"}`;
    case "find_slots": {
      const days = !a.day_from ? "any day" : a.day_to && a.day_to !== a.day_from ? `${day(a.day_from)} to ${day(a.day_to)}` : day(a.day_from);
      const time = a.exact_time ?? (a.part_of_day && a.part_of_day !== "any" ? `in the ${a.part_of_day}` : "");
      return `looking for ${!a.doctor || a.doctor === "any" ? "any doctor" : a.doctor}, ${days} ${time}`.trim();
    }
    case "propose_booking":
      return `they picked number ${a.option}`;
    case "caller_answer":
      return `the answer is “${a.answer}”`;
    case "handoff":
      return `pass them on: ${String(a.reason).replaceAll("_", " ")}`;
    default:
      return tool;
  }
}

export type Row =
  | { who: "caller"; at: number; text: string; understood: string[]; ignored: number; unsaid: string[] }
  | { who: "agent"; at: number; text: string; end: "heard" | "cut off" | "not all of it came out" | ""; reply?: { seconds: number; parts: { what: string; seconds: number }[] } }
  | { who: "clinic"; at: number; text: string; waited: number; answer: string };

const ANSWERS: Record<string, string> = {
  booked: "Booked",
  taken: "Somebody else has that time",
  refused: "Refused",
  unknown: "No answer we can trust",
};

const ENDS: Record<string, "heard" | "cut off" | "not all of it came out"> = {
  heard: "heard",
  cut_off: "cut off",
  never_spoken: "not all of it came out",
};

/** One row for each thing a person would have noticed. */
export function rows(call: Call, now = Date.now()): Row[] {
  const start = +new Date(call.started_at);
  const seconds = (e: Event) => (+new Date(e.at) - start) / 1000;
  const out: Row[] = [];
  const latest = <W extends Row["who"]>(who: W) => out.findLast((r) => r.who === who) as Extract<Row, { who: W }> | undefined;
  call.events.forEach((e, i) => {
    const d = e.data;
    if (e.kind === "caller") out.push({ who: "caller", at: seconds(e), text: d.words, understood: [], ignored: 0, unsaid: [] });
    else if (e.kind === "noise") out.push({ who: "caller", at: seconds(e), text: "(a sound, no words)", understood: [], ignored: 0, unsaid: [] });
    else if (e.kind === "agent") {
      const next = call.events.slice(i).find((x) => x.kind in ENDS && x.data.line === d.line);
      out.push({ who: "agent", at: seconds(e), text: d.text, end: next ? ENDS[next.kind] : "" });
    } else if (e.kind === "model") {
      const row = latest("caller");
      if (d.args?.reason === "neither") return; // asked whether it was an emergency, it said no
      if (row && d.ignored) row.ignored++;
      else row?.understood.push(understood(d.tool, d.args));
    } else if (e.kind === "unsaid") latest("caller")?.unsaid.push(d.text);
    else if (e.kind === "latency") {
      const caller = out.findLastIndex((r) => r.who === "caller");
      const reply = out.slice(caller).find((r) => r.who === "agent");
      if (reply?.who === "agent") reply.reply = { seconds: d.seconds, parts: d.parts };
    } else if (e.kind === "clinic") {
      const result = call.events.find((x) => x.kind === "result" && x.data.attempt === d.attempt);
      const until = result ? seconds(result) : call.ended_at ? seconds(e) : (now - start) / 1000;
      const answer = result ? ANSWERS[result.data.result] : "Nothing yet";
      out.push({ who: "clinic", at: seconds(e), text: `Please book ${d.asked}.`, waited: Math.max(0, until - seconds(e)), answer });
    }
  });
  // A booking that turned up after we had stopped waiting is part of the story too.
  const asked = latest("clinic");
  const there = clinicHas(call);
  if (asked && there) {
    const at = (+new Date(there.created_at) - start) / 1000;
    if (at > asked.at + asked.waited + 0.1)
      out.push({ who: "clinic", at, text: "It has turned up in the clinic’s system.", waited: at - asked.at, answer: "Booked" });
  }
  return out.sort((a, b) => a.at - b.at);
}
