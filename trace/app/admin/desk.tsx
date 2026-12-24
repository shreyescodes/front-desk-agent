"use client";

// The front desk's dashboard: the jobs the agent left, the clinic's schedule, its doctors and hours (hours.tsx), the
// patients and their accounts, every call, the staff, and a record of who did what. Appointments are the clinic's own system's, asked when shown.

import { useEffect, useState, type FormEvent } from "react";
import {
  ask, born, BOOKED_BY, byDay, linkFor, shortDay, standing, time, when,
  type AccountRow, type Alert, type Booked, type Invite, type Job, type Patient, type Trail,
} from "../account";
import { NewPassword, Problem, Sure, Top, useAsk, useMe, Waiting } from "../kit";
import { DoctorsAndHours } from "./hours";
import { clock, rows, verdict, week, type Call, type Listed, type Numbers } from "../read";

const TABS = [
  ["jobs", "Jobs"],
  ["appointments", "Appointments"],
  ["hours", "Doctors and hours"],
  ["patients", "Patients"],
  ["calls", "Calls"],
  ["accounts", "Accounts"],
  ["record", "Record"],
] as const;
type Tab = (typeof TABS)[number][0];

function useTab(): [Tab, (t: Tab) => void] {
  const [tab, setTab] = useState<Tab>("jobs");
  useEffect(() => {
    const read = () => setTab((TABS.find(([t]) => `#${t}` === location.hash)?.[0] ?? "jobs") as Tab);
    read();
    addEventListener("hashchange", read);
    return () => removeEventListener("hashchange", read);
  }, []);
  return [tab, (t) => (location.hash = t)];
}

export default function Desk() {
  const me = useMe("admin");
  const [tab, go] = useTab();
  const [call, openCall] = useState<string | null>(null);
  if (!me) return <main className="slip note">Looking…</main>;
  return (
    <div className="board wide">
      <Top me={me} />
      <nav className="tabs" aria-label="Front desk">
        {TABS.map(([t, name]) => (
          <a key={t} href={`#${t}`} aria-current={tab === t ? "page" : undefined}>
            {name}
          </a>
        ))}
      </nav>
      {tab === "jobs" && <Jobs onCall={(id) => (openCall(id), go("calls"))} />}
      {tab === "appointments" && <Appointments />}
      {tab === "hours" && <DoctorsAndHours />}
      {tab === "patients" && <Patients />}
      {tab === "calls" && <Calls open={call} onOpen={openCall} />}
      {tab === "accounts" && <Accounts myEmail={me.email} />}
      {tab === "record" && <Record />}
    </div>
  );
}

// --- jobs ----------------------------------------------------------------------------------------

function Jobs({ onCall }: { onCall: (id: string) => void }) {
  const [everything, setEverything] = useState(false);
  const [reply, again] = useAsk<Job[]>(`/api/admin/jobs?everything=${everything}`);
  const [numbers] = useAsk<Numbers>("/api/admin/numbers");
  const [problem, setProblem] = useState<string>();
  async function done(job: Job) {
    const r = await ask(`/api/admin/jobs/${encodeURIComponent(job.id)}/done?seen=${encodeURIComponent(job.updated_at)}`, "POST");
    setProblem(r.ok ? undefined : r.detail);
    again();
  }
  return (
    <section className="copy staff">
      <h2>Jobs the agent left for the front desk</h2>
      {numbers?.ok && numbers.data.calls > 0 && (
        <div className="note">
          <p>The last 7 days:</p>
          {week(numbers.data).map((line) => (
            <p key={line}>{line}</p>
          ))}
        </div>
      )}
      <label className="show">
        <input type="checkbox" checked={everything} onChange={(e) => setEverything(e.target.checked)} /> Show the ones that are done
      </label>
      <Problem text={problem} />
      <Waiting reply={reply}>
        {(jobs) =>
          jobs.length === 0 ? (
            <p>Nothing to do.</p>
          ) : (
            <ul className="list">
              {jobs.map((j) => (
                <li key={j.id} className={j.done_at ? "done" : undefined}>
                  <div>
                    <p className="big">{j.text}</p>
                    <p className="note">
                      {when(j.updated_at)} ·{" "}
                      <button className="plain" onClick={() => onCall(j.call_id)}>
                        the call
                      </button>
                      {j.done_at && ` · done ${when(j.done_at)}`}
                    </p>
                  </div>
                  {!j.done_at && (
                    <button className="small" onClick={() => done(j)}>
                      Done
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )
        }
      </Waiting>
    </section>
  );
}

// --- appointments --------------------------------------------------------------------------------

function Appointments() {
  const [days, setDays] = useState(14);
  const [reply, again] = useAsk<Booked[]>(`/api/admin/appointments?days=${days}`);
  const [doing, setDoing] = useState<{ id?: number; problem?: string; done?: string }>({});
  async function cancel(b: Booked) {
    setDoing({ id: b.id });
    const r = await ask(`/api/admin/appointments/${b.id}/cancel?patient_id=${b.patient_id}`, "POST");
    setDoing(r.ok ? { done: `Cancelled: ${b.first_name} ${b.last_name}, ${b.doctor}, ${when(b.starts_at)}.` } : { problem: r.detail });
    again();
  }
  return (
    <section className="copy clinic">
      <h2>The clinic’s schedule</h2>
      <p className="note">
        From today, as the clinic’s own system holds it.{" "}
        <select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="How far ahead">
          <option value={7}>Next 7 days</option>
          <option value={14}>Next 14 days</option>
          <option value={30}>Next 30 days</option>
          <option value={90}>Next 90 days</option>
        </select>
      </p>
      {doing.done && <p role="status">{doing.done}</p>}
      <Problem text={doing.problem} />
      <Waiting reply={reply}>
        {(booked) =>
          booked.length === 0 ? (
            <p>Nothing booked.</p>
          ) : (
            byDay(booked).map(({ day, visits }) => (
              <div key={day} className="day">
                <h3>{day}</h3>
                <ul className="list">
                  {visits.map((b) => (
                    <li key={b.id}>
                      <p className="time">{time(b.starts_at)}</p>
                      <div>
                        <p className="big">
                          {b.first_name} {b.last_name}
                        </p>
                        <p className="note">
                          {b.doctor}, booked {BOOKED_BY[b.booked_by] ?? b.booked_by}
                        </p>
                      </div>
                      {+new Date(b.starts_at) > Date.now() && (
                        <Sure label="Cancel" sure="Cancel it?" doing={doing.id === b.id} onYes={() => cancel(b)} />
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            ))
          )
        }
      </Waiting>
    </section>
  );
}

// --- patients ------------------------------------------------------------------------------------

function Patients() {
  const [reply, again] = useAsk<Patient[]>("/api/admin/patients");
  const [link, setLink] = useState<{ id: number; url: string; until: string } | null>(null);
  const [problem, setProblem] = useState<string>();
  const [find, setFind] = useState("");
  async function invite(p: Patient) {
    const r = await ask<Invite>(`/api/admin/patients/${p.id}/invite`, "POST");
    if (!r.ok) return setProblem(r.detail);
    setProblem(undefined);
    setLink({ id: p.id, url: linkFor(r.data, location.origin), until: r.data.expires_at });
    again();
  }
  return (
    <section className="copy clinic">
      <h2>Patients</h2>
      <p className="note">
        A patient makes an account from a link you give them. It works once, for 7 days. A new link replaces the one before,
        and is also how a patient replaces a forgotten password.
      </p>
      <AddPatient onAdded={again} />
      <Problem text={problem} />
      <label className="find">
        Find <input type="search" value={find} onChange={(e) => setFind(e.target.value)} />
      </label>
      <Waiting reply={reply}>
        {(patients) => (
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Born</th>
                <th>Account</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {patients
                .filter((p) => `${p.first_name} ${p.last_name}`.toLowerCase().includes(find.trim().toLowerCase()))
                .map((p) => {
                  const { text, can } = standing(p);
                  return (
                    <tr key={p.id}>
                      <td>
                        {p.first_name} {p.last_name}
                      </td>
                      <td>{born(p.born)}</td>
                      <td>
                        {text}
                        {link?.id === p.id && <InviteLink url={link.url} until={link.until} />}
                      </td>
                      <td className="act">
                        <button className="small" onClick={() => invite(p)}>
                          {can === "invite" ? "Invite" : "New link"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
            </tbody>
          </table>
        )}
      </Waiting>
    </section>
  );
}

function InviteLink({ url, until }: { url: string; until: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="invite">
      <p className="note">Give them this link. It works once, until {shortDay(until)}. It is not shown again.</p>
      <input readOnly value={url} onFocus={(e) => e.target.select()} aria-label="Invite link" />
      <button className="small" onClick={() => navigator.clipboard.writeText(url).then(() => setCopied(true))}>
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

function AddPatient({ onAdded }: { onAdded: () => void }) {
  const [state, setState] = useState<{ busy?: boolean; problem?: string; done?: string }>({});
  async function add(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = Object.fromEntries(new FormData(form));
    setState({ busy: true });
    const r = await ask<Patient>("/api/admin/patients", "POST", data);
    if (!r.ok) return setState({ problem: r.detail });
    setState({ done: `Added ${r.data.first_name} ${r.data.last_name}.` });
    form.reset();
    onAdded();
  }
  return (
    <details className="add">
      <summary>Add a patient to the clinic</summary>
      <form className="form row" onSubmit={add}>
        <label>
          First name
          <input name="first_name" maxLength={60} required />
        </label>
        <label>
          Last name
          <input name="last_name" maxLength={60} required />
        </label>
        <label>
          Born
          <input name="born" type="date" required />
        </label>
        <button disabled={state.busy}>Add</button>
      </form>
      <Problem text={state.problem} />
      {state.done && <p role="status">{state.done}</p>}
    </details>
  );
}

// --- calls ---------------------------------------------------------------------------------------

function Calls({ open, onOpen }: { open: string | null; onOpen: (id: string | null) => void }) {
  const [reply] = useAsk<Listed[]>("/api/admin/calls");
  return (
    <section className="copy caller">
      <h2>Calls</h2>
      <Waiting reply={reply}>
        {(calls) =>
          calls.length === 0 ? (
            <p>No calls yet.</p>
          ) : (
            <ul className="list">
              {calls.map((c) => (
                <li key={c.id} className="call-row">
                  <button className="plain wide" aria-expanded={open === c.id} onClick={() => onOpen(open === c.id ? null : c.id)}>
                    <span className="big">{when(c.started_at)}</span> · {c.outcome?.replace("_", " ") ?? "on the phone"}
                    {c.attempt && ` · attempt ${c.attempt.toLowerCase().replace("_", " ")}`}
                  </button>
                  {open === c.id && <OneCall id={c.id} />}
                </li>
              ))}
            </ul>
          )
        }
      </Waiting>
    </section>
  );
}

function OneCall({ id }: { id: string }) {
  const [reply] = useAsk<Call>(`/api/admin/calls/${encodeURIComponent(id)}`);
  return (
    <Waiting reply={reply}>
      {(call) => {
        const { headline, lie } = verdict(call);
        return (
          <div className="one-call">
            <p className={lie ? "big lie" : "big"}>{headline}</p>
            <ol className="said">
              {rows(call).map((row, i) => (
                <li key={i} className={row.who}>
                  <span className="who">{{ caller: "Caller", agent: "Agent", clinic: "Clinic" }[row.who]}</span> {row.text}
                  {row.who === "clinic" && row.answer && <span className="note"> {row.answer}</span>}
                </li>
              ))}
            </ol>
            {call.tasks.map((t) => (
              <p key={t.id} className="note">
                Job: {t.text} {t.done_at ? `(done ${clock(t.done_at)})` : ""}
              </p>
            ))}
          </div>
        );
      }}
    </Waiting>
  );
}

// --- accounts ------------------------------------------------------------------------------------

function Accounts({ myEmail }: { myEmail: string }) {
  const [reply, again] = useAsk<AccountRow[]>("/api/admin/accounts");
  const [link, setLink] = useState<{ url: string; until: string } | null>(null);
  const [problem, setProblem] = useState<string>();
  async function inviteStaff() {
    const r = await ask<Invite>("/api/admin/accounts/invite", "POST");
    if (!r.ok) return setProblem(r.detail);
    setLink({ url: linkFor(r.data, location.origin), until: r.data.expires_at });
  }
  async function turn(a: AccountRow, off: boolean) {
    const r = await ask(`/api/admin/accounts/${a.id}/disabled?on=${off}`, "POST");
    setProblem(r.ok ? undefined : r.detail);
    again();
  }
  return (
    <section className="copy staff">
      <h2>Accounts</h2>
      <p>
        <button className="small" onClick={inviteStaff}>
          Invite someone to the front desk
        </button>
      </p>
      {link && <InviteLink url={link.url} until={link.until} />}
      <Problem text={problem} />
      <Waiting reply={reply}>
        {(accounts) => (
          <table>
            <thead>
              <tr>
                <th>Email</th>
                <th>Who</th>
                <th>Last signed in</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {accounts.map((a) => (
                <tr key={a.id} className={a.disabled_at ? "done" : undefined}>
                  <td>{a.email}</td>
                  <td>{a.role === "admin" ? "Front desk" : `Patient ${a.patient_id}`}</td>
                  <td>{a.last_signed_in ? when(a.last_signed_in) : "Never"}</td>
                  <td className="act">
                    {a.email === myEmail ? (
                      <span className="note">You</span>
                    ) : a.disabled_at ? (
                      <button className="small" onClick={() => turn(a, false)}>
                        Turn on
                      </button>
                    ) : (
                      <Sure label="Turn off" sure="Sign them out and keep them out?" doing={false} onYes={() => turn(a, true)} />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Waiting>
      <details>
        <summary>
          <h3>Change your password</h3>
        </summary>
        <NewPassword email={myEmail} />
      </details>
    </section>
  );
}

// --- the record ----------------------------------------------------------------------------------

function Record() {
  const [trail] = useAsk<Trail[]>("/api/admin/audit");
  const [alerts] = useAsk<Alert[]>("/api/admin/alerts");
  return (
    <section className="copy staff">
      <h2>Who did what</h2>
      <p className="note">Signing in, looking at patients and calls, invites, cancels, doctors and hours, and accounts. The last 200.</p>
      <Waiting reply={trail}>
        {(rows) => (
          <table>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td>{when(r.at)}</td>
                  <td>{r.email ?? "nobody signed in"}</td>
                  <td>
                    {r.action}
                    {r.target && <span className="note"> · {r.target}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Waiting>
      <h2 className="gap">Alerts</h2>
      <Waiting reply={alerts}>
        {(rows) =>
          rows.length === 0 ? (
            <p>None.</p>
          ) : (
            <ul className="list">
              {rows.map((a) => (
                <li key={a.key}>
                  <p>{a.text}</p>
                  <p className="note">
                    {when(a.at)} · {a.sent_at ? "sent" : "not sent yet"}
                  </p>
                </li>
              ))}
            </ul>
          )
        }
      </Waiting>
    </section>
  );
}
