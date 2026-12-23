import assert from "node:assert/strict";
import { test } from "node:test";
import { rows, verdict, week, type Appointment, type Attempt, type Call } from "./read.ts";

const TEN = "2027-01-12T15:00:00+00:00";
const there: Appointment = { doctor: "Dr. Patel", doctor_id: 1, starts_at: TEN, created_at: TEN, booked_by: "agent" };
const attempt = (state: Attempt["state"], clinic_has: Appointment[] | null): Attempt => ({
  id: "a", doctor_id: 1, doctor_name: "Dr. Patel", starts_at: TEN, sent_at: TEN, state, clinic_has,
});

function call(line: string | null, attempts: Attempt[], more: Partial<Call> = {}): Call {
  const at = TEN;
  const events = line
    ? [{ id: 1, at, kind: "agent", data: { line, text: "..." } }, { id: 2, at, kind: "heard", data: { line } }]
    : [];
  const row = { id: "c", started_at: at, ended_at: at, outcome: "choose", mine: true, shown: false, cost_usd: null };
  return { ...row, tasks: [], events, attempts, ...more };
}

test("told booked, and it is", () => {
  assert.match(verdict(call("booked", [attempt("BOOKED", [there])])).headline, /agrees/);
});

test("told booked, and it is not: the page must shout", () => {
  const v = verdict(call("booked", [attempt("BOOKED", [])]));
  assert.equal(v.lie, true);
});

test("another appointment of the same patient does not count", () => {
  const other = { ...there, starts_at: "2027-01-13T15:00:00+00:00" };
  assert.equal(verdict(call("booked", [attempt("BOOKED", [other])])).lie, true);
});

test("told not confirmed, booked later", () => {
  assert.match(verdict(call("unconfirmed", [attempt("BOOKED", [there])])).headline, /booked it since/);
});

test("the front desk has called them since", () => {
  const job = { id: "a", text: "Call them", updated_at: TEN, done_at: TEN };
  const late = call("unconfirmed", [attempt("BOOKED", [there])], { tasks: [job] });
  assert.match(verdict(late).headline, /the front desk has dealt with it/);
  assert.match(verdict({ ...late, tasks: [job, { ...job, id: "c", done_at: null }] }).headline, /has to call/);
});

test("told not confirmed, still nothing", () => {
  assert.match(verdict(call("unconfirmed", [attempt("UNKNOWN", [])])).headline, /still looking/);
});

test("the bot died in the middle", () => {
  const dead = call(null, [attempt("BOOKED", [there])], { ended_at: null });
  assert.match(verdict(dead).headline, /left before hearing it/);
});

test("the bot died before anything was booked", () => {
  const dead = call("read_back", [], { outcome: "broke_off" });
  assert.match(verdict(dead).headline, /went dead.*front desk has to call/);
});

test("a line with no sound is not shown as heard", () => {
  const events = [
    { id: 1, at: TEN, kind: "agent", data: { line: "booked", text: "You're booked." } },
    { id: 2, at: TEN, kind: "never_spoken", data: { line: "booked" } },
  ];
  const quiet = call(null, [attempt("BOOKED", [there])], { events, outcome: "booked" });
  assert.equal((rows(quiet)[0] as { end: string }).end, "not all of it came out");
  assert.match(verdict(quiet).headline, /left before hearing it/);
});

test("the clinic does not answer the page either", () => {
  assert.match(verdict(call("unconfirmed", [attempt("UNKNOWN", null)])).headline, /nobody knows yet/);
});

test("the week says only what was measured", () => {
  const n = { calls: 3, booked: 0, handed_off: 1, agreed: 0, lies: 0, dollars: null, replies: 0, half: null, most: null };
  assert.deepEqual(week(n), ["3 calls: 0 booked, 1 passed to the front desk."]);
  const all = week({ ...n, booked: 2, agreed: 1, lies: 1, dollars: 0.0412, replies: 9, half: 1.24, most: 2.31 });
  assert.match(all[1], /checked with the clinic: 2. The clinic disagreed: 1/);
  assert.match(all[2], /within 1.2\u00a0s, and 95 in 100 within 2.3\u00a0s/);
  assert.match(all[3], /\$0.041 /);
});

test("a slow answer is measured from the question to the result", () => {
  const events = [
    { id: 1, at: "2027-01-12T15:00:10Z", kind: "clinic", data: { asked: "Dr. Patel, Tuesday", attempt: "a" } },
    { id: 2, at: "2027-01-12T15:00:15Z", kind: "result", data: { result: "unknown", attempt: "a" } },
  ];
  const [row] = rows({ ...call(null, []), started_at: "2027-01-12T15:00:00Z", events });
  assert.deepEqual(row, { who: "clinic", at: 10, text: "Please book Dr. Patel, Tuesday.", waited: 5, answer: "No answer we can trust" });
});

test("a booking that turns up later gets its own row", () => {
  const events = [
    { id: 1, at: "2027-01-12T15:00:10Z", kind: "clinic", data: { asked: "Dr. Patel, Tuesday", attempt: "a" } },
    { id: 2, at: "2027-01-12T15:00:15Z", kind: "result", data: { result: "unknown", attempt: "a" } },
  ];
  const late = { ...there, created_at: "2027-01-12T15:00:22Z" };
  const all = rows({ ...call(null, [attempt("BOOKED", [late])]), started_at: "2027-01-12T15:00:00Z", events });
  assert.deepEqual(all.map((r) => [r.at, r.who === "clinic" && r.answer]), [[10, "No answer we can trust"], [22, "Booked"]]);
});
