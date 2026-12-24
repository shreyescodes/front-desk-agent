import assert from "node:assert/strict";
import { test } from "node:test";
import {
  born, byDay, callBack, canCancel, different, ended, linkFor, offers, standing, tokenFrom, wallTime, weekLines, when, why,
  type Booked, type Doctor, type MyCall, type Patient, type Special,
} from "./account.ts";

const TEN = "2027-01-12T15:00:00+00:00"; // 10 AM at the clinic
const call = (more: Partial<MyCall>): MyCall => ({ id: "c", started_at: TEN, ended_at: TEN, outcome: null, conversation: [], ...more });

test("times are the clinic's, wherever the reader is", () => {
  assert.equal(when(TEN), "Tuesday, January 12 at 10 AM");
  assert.equal(when("2027-01-12T15:30:00+00:00"), "Tuesday, January 12 at 10:30 AM");
});

test("a birth date is a date, not a moment that a time zone can move to the day before", () => {
  assert.equal(born("1987-02-14"), "February 14, 1987");
});

test("only an appointment that has not started can be cancelled from here", () => {
  const visit = { id: 1, doctor: "Dr. Patel", starts_at: TEN, ends_at: TEN };
  assert.equal(canCancel(visit, new Date("2027-01-12T14:59:00Z")), true);
  assert.equal(canCancel(visit, new Date(TEN)), false);
});

test("a call that was not confirmed says the front desk will call, and never that they are booked", () => {
  assert.match(ended(call({ outcome: "unconfirmed" }), new Date()), /front desk will call/);
  assert.doesNotMatch(ended(call({ outcome: "unconfirmed" }), new Date()), /\bbooked\b/);
  assert.equal(ended(call({ outcome: "choose" }), new Date()), "No appointment was made");
  assert.equal(ended(call({ ended_at: null }), new Date(Date.parse(TEN) + 60_000)), "On the phone now");
  assert.equal(ended(call({ ended_at: null }), new Date(Date.parse(TEN) + 3_600_000)), "The line went dead");
});

test("a call-back says what it is about only when there was a booking", () => {
  const open = { id: "t", asked_at: TEN, done_at: null, doctor: null, starts_at: null };
  assert.equal(callBack(open), "The front desk will call you back.");
  assert.equal(callBack({ ...open, doctor: "Dr. Shah", starts_at: TEN }), "The front desk will call you back about Dr. Shah on Tuesday, January 12 at 10 AM.");
  assert.equal(callBack({ ...open, done_at: TEN }), "The front desk dealt with this on Tuesday, January 12.");
});

test("the invite token is what follows the #", () => {
  assert.equal(tokenFrom("#abc-DEF_123"), "abc-DEF_123");
  assert.equal(tokenFrom(""), "");
  assert.equal(linkFor({ link: "/welcome/#t", expires_at: TEN }, "https://desk.example/"), "https://desk.example/welcome/#t");
});

test("a refusal is shown in words", () => {
  assert.equal(why(401, { detail: "Sign in first." }), "Sign in first.");
  assert.match(why(422, { detail: [{ loc: ["body", "email"] }] }), /form/);
  assert.match(why(502, null), /not answering/);
});

test("the schedule is grouped by the clinic's day", () => {
  const at = (iso: string): Booked => ({ id: 1, doctor: "Dr. Patel", patient_id: 1, first_name: "A", last_name: "B", starts_at: iso, ends_at: iso, booked_by: "desk" });
  const days = byDay([at("2027-01-12T15:00:00Z"), at("2027-01-13T03:00:00Z"), at("2027-01-13T15:00:00Z")]);
  assert.deepEqual(days.map((d) => [d.day, d.visits.length]), [["Tuesday, January 12", 2], ["Wednesday, January 13", 1]]);
});

test("where a patient's account stands", () => {
  const p: Patient = { id: 1, first_name: "A", last_name: "B", born: "1990-01-01", phone: "", account: null, invite_until: null };
  assert.deepEqual(standing(p), { text: "No account", can: "invite" });
  assert.equal(standing({ ...p, invite_until: TEN }).can, "new link");
  const account = { id: "x", role: "patient" as const, email: "a@b.example", patient_id: 1, made_at: TEN, disabled_at: null, locked_until: null, last_signed_in: null };
  assert.equal(standing({ ...p, account }).text, "Has an account (a@b.example)");
  assert.equal(standing({ ...p, account: { ...account, disabled_at: TEN } }).text, "Account turned off");
});

test("a time on the clinic's wall is read as written, with no time zone in between", () => {
  assert.deepEqual(["00:00:00", "09:00:00", "12:00:00", "13:30:00"].map(wallTime), ["12 AM", "9 AM", "12 PM", "1:30 PM"]);
});

test("a week puts the days that are the same together, and leaves out the days with no hours", () => {
  const nine = (weekday: number) => ({ weekday, opens: "09:00:00", closes: "12:00:00" });
  assert.deepEqual(weekLines([0, 1, 2].map(nine)), ["Monday to Wednesday: 9 AM to 12 PM"]);
  assert.deepEqual(weekLines([nine(0), nine(2), { weekday: 2, opens: "13:00:00", closes: "17:00:00" }, nine(4)]), [
    "Monday and Friday: 9 AM to 12 PM",
    "Wednesday: 9 AM to 12 PM and 1 PM to 5 PM",
  ]);
  assert.deepEqual(weekLines([]), []);
});

test("a day that is different says who, when and why", () => {
  const doctors = [{ id: 1, name: "Dr. Patel", visit_minutes: 30, seeing: true, hours: [] }] satisfies Doctor[];
  const s: Special = { id: 1, doctor_id: null, first: "2027-01-01", last: "2027-01-01", closed: true, opens: null, closes: null, why: "New Year" };
  assert.equal(different(s, doctors), "Everyone closed Fri, Jan 1, 2027 (New Year)");
  assert.equal(
    different({ ...s, doctor_id: 1, last: "2027-01-02", closed: false, opens: "10:00:00", closes: "14:00:00", why: "" }, doctors),
    "Dr. Patel open Fri, Jan 1, 2027 to Sat, Jan 2, 2027, 10 AM to 2 PM",
  );
});

test("what the agent can offer is in order, by day and then by doctor", () => {
  const at = (doctor: string, starts_at: string) => ({ doctor, starts_at, ends_at: starts_at });
  assert.deepEqual(offers([at("Dr. Lee", "2027-01-12T15:30:00+00:00"), at("Dr. Patel", TEN), at("Dr. Lee", TEN), at("Dr. Lee", "2027-01-13T15:00:00+00:00")]), [
    { day: "Tuesday, January 12", doctors: [{ name: "Dr. Patel", times: ["10 AM"] }, { name: "Dr. Lee", times: ["10 AM", "10:30 AM"] }] },
    { day: "Wednesday, January 13", doctors: [{ name: "Dr. Lee", times: ["10 AM"] }] },
  ]);
  assert.deepEqual(offers([]), []);
});
