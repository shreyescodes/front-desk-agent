"use client";

// Doctors and hours: who sees patients, when, and the days that are different. The agent asks the clinic at the start of
// every call, so what is saved here is what the next caller is offered. Whether a change makes sense is the clinic's to say.

import { useState, type FormEvent } from "react";
import {
  ask, different, offers, weekLines, when, WEEKDAYS,
  type Booked, type Doctor, type Hours, type Opening, type Setup, type Special,
} from "../account";
import { Problem, Sure, useAsk, Waiting } from "../kit";

export function DoctorsAndHours() {
  const [setup, askSetup] = useAsk<Setup>("/api/admin/setup");
  const [open, askOpen] = useAsk<Opening[]>("/api/admin/openings?days=7");
  const again = () => (askSetup(), askOpen());
  return (
    <>
      <section className="copy clinic">
        <h2>Doctors and hours</h2>
        <p className="note">The next caller is offered what you save here. A call that has started keeps the times it was given, and the clinic refuses one that has closed since.</p>
        <Waiting reply={setup}>
          {({ doctors, special, outside }) => (
            <>
              {outside.length > 0 && <Outside visits={outside} onChanged={again} />}
              <ul className="list">
                {doctors.map((d) => (
                  <OneDoctor key={d.id} doctor={d} onSaved={again} />
                ))}
              </ul>
              <AddDoctor onAdded={again} />
              <h2 className="gap">Days that are different</h2>
              <Days special={special} doctors={doctors} onChanged={again} />
            </>
          )}
        </Waiting>
      </section>
      <section className="copy caller">
        <h2>What the agent can offer, the next 7 days</h2>
        <Waiting reply={open}>{(slots) => <Offers slots={slots} />}</Waiting>
      </section>
    </>
  );
}

// --- visits that are now outside the hours -------------------------------------------------------

function Outside({ visits, onChanged }: { visits: Booked[]; onChanged: () => void }) {
  const [doing, setDoing] = useState<{ id?: number; problem?: string }>({});
  async function cancel(b: Booked) {
    setDoing({ id: b.id });
    const r = await ask(`/api/admin/appointments/${b.id}/cancel?patient_id=${b.patient_id}`, "POST");
    setDoing(r.ok ? {} : { problem: r.detail });
    onChanged();
  }
  return (
    <div className="problem">
      <p className="big">Booked at a time that is now closed. Nobody has told these patients: call them.</p>
      <Problem text={doing.problem} />
      <ul className="list">
        {visits.map((b) => (
          <li key={b.id}>
            <div>
              {b.first_name} {b.last_name}, {b.doctor}, {when(b.starts_at)}
            </div>
            <Sure label="Cancel" sure="Cancel it?" doing={doing.id === b.id} onYes={() => cancel(b)} />
          </li>
        ))}
      </ul>
    </div>
  );
}

// --- one doctor ----------------------------------------------------------------------------------

function OneDoctor({ doctor, onSaved }: { doctor: Doctor; onSaved: () => void }) {
  const [editing, setEditing] = useState(false);
  const lines = weekLines(doctor.hours);
  return (
    <li className="call-row">
      <div className="head">
        <div>
          <p className="big">{doctor.name}</p>
          <p className="note">{doctor.seeing ? `${doctor.visit_minutes}-minute visits` : "Not seeing patients: the agent does not offer them"}</p>
          {doctor.seeing && (lines.length ? lines.map((l) => <p key={l}>{l}</p>) : <p>No hours yet, so nothing can be booked.</p>)}
        </div>
        {!editing && (
          <button className="small" onClick={() => setEditing(true)} aria-label={`Change ${doctor.name}`}>
            Change
          </button>
        )}
      </div>
      {editing && <ChangeDoctor doctor={doctor} onClose={() => setEditing(false)} onSaved={onSaved} />}
    </li>
  );
}

type Draft = Hours & { key: number };

function ChangeDoctor({ doctor, onClose, onSaved }: { doctor: Doctor; onClose: () => void; onSaved: () => void }) {
  const [hours, setHours] = useState<Draft[]>(() => doctor.hours.map((h, key) => ({ ...h, key })));
  const [next, setNext] = useState(doctor.hours.length);
  const [state, setState] = useState<{ busy?: boolean; problem?: string }>({});
  const change = (key: number, to: Partial<Hours>) => setHours((all) => all.map((h) => (h.key === key ? { ...h, ...to } : h)));
  function add(weekday: number) {
    const last = hours.filter((h) => h.weekday === weekday).at(-1);
    const more = last ? { opens: last.closes, closes: "" } : { opens: "09:00", closes: "17:00" };
    setHours((all) => [...all, { weekday, ...more, key: next }]);
    setNext((n) => n + 1);
  }
  function copyMonday() {
    const monday = hours.filter((h) => h.weekday === 0);
    const rest = [1, 2, 3, 4].flatMap((weekday) => monday.map((h) => ({ ...h, weekday })));
    setHours([...monday, ...rest, ...hours.filter((h) => h.weekday > 4)].map((h, i) => ({ ...h, key: next + i })));
    setNext((n) => n + monday.length * 5 + hours.length);
  }
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setState({ busy: true });
    const r = await ask(`/api/admin/setup/doctors/${doctor.id}`, "PUT", {
      name: form.get("name"),
      visit_minutes: Number(form.get("visit_minutes")),
      seeing: form.get("seeing") === "on",
      hours: hours.map(({ weekday, opens, closes }) => ({ weekday, opens, closes })),
    });
    if (!r.ok) return setState({ problem: r.detail });
    onSaved();
    onClose();
  }
  return (
    <form className="form" onSubmit={save}>
      <div className="form row">
        <label>
          Name, as the agent says it
          <input name="name" defaultValue={doctor.name} maxLength={60} required />
        </label>
        <label>
          Minutes for a visit
          <input name="visit_minutes" type="number" min={5} max={240} step={5} defaultValue={doctor.visit_minutes} required />
        </label>
      </div>
      <label className="show">
        <input type="checkbox" name="seeing" defaultChecked={doctor.seeing} /> Seeing patients
      </label>
      <table className="week-hours">
        <tbody>
          {WEEKDAYS.map((name, weekday) => (
            <tr key={name}>
              <td>{name}</td>
              <td>
                {hours
                  .filter((h) => h.weekday === weekday)
                  .map((h) => (
                    <span key={h.key} className="range">
                      <input type="time" value={h.opens.slice(0, 5)} onChange={(e) => change(h.key, { opens: e.target.value })} aria-label={`${name}, opens`} required /> to{" "}
                      <input type="time" value={h.closes.slice(0, 5)} onChange={(e) => change(h.key, { closes: e.target.value })} aria-label={`${name}, closes`} required />
                      <button type="button" className="small plain" onClick={() => setHours((all) => all.filter((x) => x.key !== h.key))} aria-label={`Remove these hours on ${name}`}>
                        Remove
                      </button>
                    </span>
                  ))}
                <button type="button" className="small plain" onClick={() => add(weekday)} aria-label={`Add hours on ${name}`}>
                  Add hours
                </button>
                {weekday === 0 && hours.some((h) => h.weekday === 0) && (
                  <button type="button" className="small plain" onClick={copyMonday}>
                    Same Tuesday to Friday
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <Problem text={state.problem} />
      <p>
        <button disabled={state.busy}>Save</button>{" "}
        <button type="button" className="small plain" onClick={onClose}>
          Do not save
        </button>
      </p>
    </form>
  );
}

function AddDoctor({ onAdded }: { onAdded: () => void }) {
  const [state, setState] = useState<{ busy?: boolean; problem?: string; done?: string }>({});
  async function add(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    setState({ busy: true });
    const r = await ask<Doctor>("/api/admin/setup/doctors", "POST", { name: data.get("name"), visit_minutes: Number(data.get("visit_minutes")) });
    if (!r.ok) return setState({ problem: r.detail });
    setState({ done: `Added ${r.data.name}. Press Change to give them hours.` });
    form.reset();
    onAdded();
  }
  return (
    <details className="add">
      <summary>Add a doctor</summary>
      <form className="form row" onSubmit={add}>
        <label>
          Name, as the agent says it
          <input name="name" maxLength={60} placeholder="Dr. Rao" required />
        </label>
        <label>
          Minutes for a visit
          <input name="visit_minutes" type="number" min={5} max={240} step={5} defaultValue={30} required />
        </label>
        <button disabled={state.busy}>Add</button>
      </form>
      <Problem text={state.problem} />
      {state.done && <p role="status">{state.done}</p>}
    </details>
  );
}

// --- days that are different ---------------------------------------------------------------------

function Days({ special, doctors, onChanged }: { special: Special[]; doctors: Doctor[]; onChanged: () => void }) {
  const [problem, setProblem] = useState<string>();
  async function drop(s: Special) {
    const r = await ask(`/api/admin/setup/special/${s.id}`, "DELETE");
    setProblem(r.ok ? undefined : r.detail);
    onChanged();
  }
  return (
    <>
      <Problem text={problem} />
      {special.length === 0 ? (
        <p>None. Holidays, days off, blocked hours and extra hours go here.</p>
      ) : (
        <ul className="list">
          {special.map((s) => (
            <li key={s.id}>
              <div>{different(s, doctors)}</div>
              <Sure label="Remove" sure="Go back to the usual hours?" doing={false} onYes={() => drop(s)} />
            </li>
          ))}
        </ul>
      )}
      <AddDays doctors={doctors} onAdded={onChanged} />
    </>
  );
}

function AddDays({ doctors, onAdded }: { doctors: Doctor[]; onAdded: () => void }) {
  const [closed, setClosed] = useState(true);
  const [allDay, setAllDay] = useState(true);
  const [state, setState] = useState<{ busy?: boolean; problem?: string; done?: string }>({});
  const timed = !closed || !allDay; // extra hours need times: "open all day" would offer 3 in the morning
  async function add(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    const text = (k: string) => String(data.get(k) ?? "");
    setState({ busy: true });
    const r = await ask("/api/admin/setup/special", "POST", {
      doctor_id: text("doctor_id") ? Number(text("doctor_id")) : null,
      first: text("first"),
      last: text("last") || text("first"),
      closed,
      opens: timed ? text("opens") : null,
      closes: timed ? text("closes") : null,
      why: text("why"),
    });
    if (!r.ok) return setState({ problem: r.detail });
    setState({ done: "Saved." });
    form.reset();
    setClosed(true);
    setAllDay(true);
    onAdded();
  }
  return (
    <details className="add">
      <summary>Add a day off, blocked hours or extra hours</summary>
      <form className="form" onSubmit={add}>
        <div className="form row">
          <label>
            Who
            <select name="doctor_id" defaultValue="">
              <option value="">Everyone</option>
              {doctors.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            What
            <select value={closed ? "closed" : "open"} onChange={(e) => setClosed(e.target.value === "closed")}>
              <option value="closed">Closed</option>
              <option value="open">Extra hours</option>
            </select>
          </label>
        </div>
        <div className="form row">
          <label>
            First day
            <input name="first" type="date" required />
          </label>
          <label>
            <span>
              Last day <span className="note">if more than one</span>
            </span>
            <input name="last" type="date" />
          </label>
        </div>
        {closed && (
          <label className="show">
            <input type="checkbox" checked={allDay} onChange={(e) => setAllDay(e.target.checked)} /> All day
          </label>
        )}
        {timed && (
          <div className="form row">
            <label>
              From
              <input name="opens" type="time" required />
            </label>
            <label>
              Until
              <input name="closes" type="time" required />
            </label>
          </div>
        )}
        <label>
          <span>
            Why <span className="note">for the front desk, never said to a caller</span>
          </span>
          <input name="why" maxLength={100} />
        </label>
        <Problem text={state.problem} />
        {state.done && <p role="status">{state.done}</p>}
        <button disabled={state.busy}>Save</button>
      </form>
    </details>
  );
}

// --- what the agent can offer --------------------------------------------------------------------

function Offers({ slots }: { slots: Opening[] }) {
  if (slots.length === 0) return <p>Nothing. A caller would be told that there is no opening.</p>;
  return offers(slots).map(({ day, doctors }) => (
    <div key={day} className="day">
      <h3>{day}</h3>
      {doctors.map(({ name, times }) => (
        <p key={name}>
          <strong>{name}</strong> {times.join(", ")}
        </p>
      ))}
    </div>
  ));
}
