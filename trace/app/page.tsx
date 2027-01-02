"use client";

import { useEffect, useRef, useState } from "react";
import { dial, type Line } from "./phone";
import { clinicHas, clock, rows, told, verdict, visit, week, type Call, type Listed, type Numbers, type Row, type Task } from "./read";

type Switches = { fault: string; down: boolean };
type Me = { owner: boolean; name: string; born: string; keep_days: number };

const FAULTS = [
  { name: "works", set: { fault: "none" } },
  { name: "takes 3 seconds to answer", set: { fault: "slow", late_by: 3 } },
  { name: "never answers", set: { fault: "hangs" } },
  { name: "never answers, and books it 12 seconds later", set: { fault: "commits_late", late_by: 12 } },
  { name: "books it, then loses the reply", set: { fault: "reply_lost" } },
  { name: "returns an error", set: { fault: "error" } },
  { name: "is down", set: { fault: "none", down: true } },
];

const PARTS: Record<string, string> = {
  "endpointing wait": "being sure they had finished",
  transcription: "hearing",
  "turn detection": "being sure they had finished",
  "LLM inference": "understanding",
  "function handler": "asking the clinic",
  pipeline: "finding the voice",
};

async function get<T>(path: string): Promise<T | null> {
  try {
    const reply = await fetch(path, { cache: "no-store" });
    return reply.ok ? await reply.json() : null;
  } catch {
    return null;
  }
}

/** Poll only a visible tab. A slow response must never overwrite a newer transcript. */
function useLatest<T>(path: string | null, every = 1000): T | null | undefined {
  const [value, setValue] = useState<{ path: string; data: T | null }>();
  useEffect(() => {
    if (!path) return;
    let stop = false;
    let pending = false;
    const look = async () => {
      if (pending || document.hidden) return;
      pending = true;
      const data = await get<T>(path);
      pending = false;
      if (!stop) setValue({ path, data });
    };
    look();
    const timer = setInterval(look, every);
    document.addEventListener("visibilitychange", look);
    return () => {
      stop = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", look);
    };
  }, [path, every]);
  return value && value.path === path ? value.data : undefined;
}

export default function Page() {
  const [picked, pick] = useState<string | null>(null); // null: follow the newest call
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => void get<Me>("/api/me").then(setMe), []);
  const calls = useLatest<Listed[]>("/api/calls");
  const newest = (calls?.find((c) => c.mine) ?? calls?.[0])?.id ?? null; // a visitor's own call before the owner's
  // Dial returns the id before the calls list refreshes. Only accelerate this live transcript.
  const [live, setLive] = useState<string | null>(null);
  const id = picked ?? live ?? newest;
  const call = useLatest<Call>(id && `/api/calls/${id}`, live && live === id ? 250 : 1000);
  return (
    <div className="desk">
      <main>
        {call ? <OneCall key={call.id} call={call} owner={Boolean(me?.owner)} /> : <Nothing running={calls !== null} waiting={calls === undefined || Boolean(id)} />}
      </main>
      <aside>
        <p className="sign-in">
          Front desk or patient? <a href="/login/">Sign in</a>
        </p>
        <Phone me={me} setMe={setMe} onDial={() => pick(null)} onLive={setLive} />
        {me && <ClinicSwitch key={me.name + me.born} />}
        {calls && calls.length > 0 && (
          <nav aria-label="Calls">
            <h2>Calls</h2>
            <ul>
              {calls.map((c) => (
                <li key={c.id}>
                  <button aria-current={c.id === id} onClick={() => pick(c.id === newest ? null : c.id)}>
                    <time>{clock(c.started_at)}</time> {summary(c)}
                  </button>
                </li>
              ))}
            </ul>
          </nav>
        )}
        <Week />
      </aside>
    </div>
  );
}

function summary(c: Listed): string {
  if (c.outcome === "broke_off") return "Line went dead";
  if (!c.ended_at && c.attempt !== "BOOKED") return Date.now() - +new Date(c.started_at) < 400_000 ? "On the phone" : "Line went dead";
  const by: Record<string, string> = { BOOKED: "Booked", UNKNOWN: "Not confirmed", NOT_BOOKED: "Never booked", TAKEN: "Time was taken", SENT: "Waiting" };
  if (c.attempt === "BOOKED" && c.outcome === "unconfirmed") return "Booked late";
  if (c.attempt && c.outcome !== "handed_off") return by[c.attempt] ?? c.attempt;
  return { handed_off: "Front desk", left: "Said goodbye" }[c.outcome ?? ""] ?? "Nothing booked";
}

function Nothing({ running, waiting }: { running: boolean; waiting: boolean }) {
  if (!running)
    return (
      <>
        <h1>The back office is not running.</h1>
        <p>If this is your own copy, start it with make demo. If not, try again in a minute.</p>
      </>
    );
  if (waiting) return <h1>Looking for calls.</h1>;
  return (
    <>
      <h1>No calls yet.</h1>
      <p>Press “Call the front desk” and say hello. The call shows up here while you talk.</p>
    </>
  );
}

function OneCall({ call, owner }: { call: Call; owner: boolean }) {
  const { headline, lie } = verdict(call);
  return (
    <>
      <h1 className={lie ? "lie" : undefined} aria-live="polite">
        {headline}
      </h1>
      <Copies call={call} />
      <h2>The call</h2>
      {!call.mine && !owner && <p className="note">An earlier call by the owner of this demo. Yours will show up here when you make one.</p>}
      {call.ended_at && !call.events.some((e) => e.kind !== "latency") && <p>What was said has been deleted.</p>}
      <ol className="call">
        {rows(call).map((row, i) => (
          <li key={i} className={row.who}>
            <time>{row.at.toFixed(1)} s</time>
            <span className="who">{{ caller: "Caller", agent: "Agent", clinic: "Clinic" }[row.who]}</span>
            <Said row={row} />
          </li>
        ))}
      </ol>
      <p className="note end">
        Call {call.id}
        {Boolean(call.cost_usd) && `. It cost $${call.cost_usd!.toFixed(3)}`}.
      </p>
      {owner && (
        <label className="show">
          <input type="checkbox" checked={call.shown} onChange={(e) => fetch(`/api/calls/${call.id}/shown?on=${e.target.checked}`, { method: "PUT" })} />
          Let every visitor see this call
        </label>
      )}
    </>
  );
}

/** The same appointment three times: what each side has in its hands. */
function Copies({ call }: { call: Call }) {
  const heard = told(call);
  const has = clinicHas(call);
  const last = call.attempts.at(-1);
  const looking = last?.state === "UNKNOWN" || last?.state === "SENT";
  const late = has && last ? (+new Date(has.created_at) - +new Date(last.sent_at)) / 1000 : 0;
  return (
    <div className="copies">
      <Copy name="Caller’s copy" side="caller" now={heard?.line ?? ""}>
        {heard ? <p>“{heard.text}”</p> : <p>Nothing about a booking.</p>}
        {heard && !heard.heard && <p className="note">{call.ended_at ? "They did not hear all of it." : "Being said now."}</p>}
      </Copy>
      <Copy name="Clinic’s copy" side="clinic" now={has ? "there" : ""}>
        {has ? (
          <>
            <p>
              {has.doctor}
              <br />
              {visit(has.starts_at)}
            </p>
            <p className="note">
              Entered at {clock(has.created_at, true)}
              {late > 1 && `, ${late.toFixed(0)} seconds after we asked`}.
            </p>
          </>
        ) : (
          <>
            <p>{has === undefined ? "No answer from the clinic’s system." : "Nothing."}</p>
            {looking && <p className="note">Looking again every few seconds.</p>}
          </>
        )}
      </Copy>
      <Copy name="Front desk’s copy" side="staff" now={call.tasks.map((t) => t.text + t.done_at).join()}>
        {call.tasks.length ? call.tasks.map((t) => <Job key={t.id} job={t} />) : <p>Nothing to do.</p>}
      </Copy>
    </div>
  );
}

function Job({ job }: { job: Task }) {
  const [sent, setSent] = useState(false);
  async function done() {
    setSent(true);
    await fetch(`/api/tasks/${job.id}/done?seen=${encodeURIComponent(job.updated_at)}`, { method: "POST" }).catch(() => null);
    setSent(false);
  }
  return (
    <div>
      <p>{job.text}</p>
      {job.done_at ? (
        <p className="note">Done at {clock(job.done_at)}.</p>
      ) : (
        <button disabled={sent} onClick={done}>
          Mark as done
        </button>
      )}
    </div>
  );
}

function Copy({ name, side, now, children }: { name: string; side: string; now: string; children: React.ReactNode }) {
  const before = useRef(now);
  const [changed, setChanged] = useState(0);
  useEffect(() => {
    if (before.current !== now) setChanged((n) => n + 1); // draw the eye to a copy that was just filled in
    before.current = now;
  }, [now]);
  return (
    <section className={side} key={changed} data-changed={changed > 0}>
      <h2>{name}</h2>
      {children}
    </section>
  );
}

function Said({ row }: { row: Row }) {
  if (row.who === "caller")
    return (
      <div>
        <p className="words">{row.text}</p>
        {row.understood.length > 0 && <p className="note">Understood: {row.understood.join(", then ")}.</p>}
        {[...new Set(row.unsaid)].map((text) => (
          <p className="note" key={text}>
            Written by the model, never spoken: <s>{text}</s>
          </p>
        ))}
        {row.ignored > 0 && <p className="note">{row.ignored === 1 ? "One more thing it asked for was" : `${row.ignored} more things it asked for were`} not allowed.</p>}
      </div>
    );
  if (row.who === "clinic")
    return (
      <div>
        <p>{row.text}</p>
        <p className="wait">
          <span className="bar" style={{ width: `${Math.min(100, row.waited * 8)}%` }} />
          <span>
            {row.answer} after {row.waited.toFixed(1)} s
          </span>
        </p>
      </div>
    );
  return (
    <div>
      <p>
        {row.text} {row.end && row.end !== "heard" && <span className="note">({row.end})</span>}
      </p>
      {row.reply && row.reply.seconds >= 0.05 && (
        <p className="note">
          Reply took {row.reply.seconds.toFixed(1)} s{parts(row.reply.parts)}.
        </p>
      )}
    </div>
  );
}

function parts(all: { what: string; seconds: number }[]): string {
  const sums = new Map<string, number>();
  for (const { what, seconds } of all) sums.set(PARTS[what] ?? what, (sums.get(PARTS[what] ?? what) ?? 0) + seconds);
  const details = [...sums].filter(([, s]) => s >= 0.05).map(([what, s]) => `${s.toFixed(1)} ${what}`).join(", ");
  return details ? ` (${details})` : "";
}

const birthday = new Intl.DateTimeFormat("en-US", { dateStyle: "long", timeZone: "UTC" });

function Phone({ me, setMe, onDial, onLive }: {
  me: Me | null;
  setMe: (me: Me) => void;
  onDial: () => void;
  onLive: (callId: string | null) => void;
}) {
  const [line, setLine] = useState<Line | "dialling" | null>(null);
  const [problem, setProblem] = useState("");
  async function call() {
    setProblem("");
    setLine("dialling");
    onDial();
    try {
      setLine(await dial(() => {
        onLive(null);
        setLine(null);
      }, onLive));
    } catch (e) {
      const refused = e instanceof DOMException && e.name === "NotAllowedError";
      setProblem(refused ? "The browser did not allow the microphone. Allow it for this page and call again." : String((e as Error).message));
      setLine(null);
    }
  }
  const on = line && line !== "dialling" ? line : null;
  return (
    <div className="phone">
      <button disabled={line === "dialling"} onClick={() => (on ? on.hangUp() : call())}>
        {on ? "Hang up" : line ? "Dialling" : "Call the front desk"}
      </button>
      {problem && <p role="alert">{problem}</p>}
      {me && (
        <>
          <p>
            For this call you are <strong>{me.name}</strong>, born {birthday.format(new Date(me.born))}. Ask for an appointment.
          </p>
          <p className="note">Wear headphones, or the agent hears itself.</p>
          {!me.owner && (
            <p className="note">
              What you say is written down, for you and the owner of this demo to see, and deleted after {me.keep_days} days. Everything here is made up, so please say nothing real about yourself.
            </p>
          )}
          {!line && (
            <button className="plain" onClick={() => fetch("/api/me", { method: "POST" }).then(async (r) => r.ok && setMe(await r.json()))}>
              Be somebody else
            </button>
          )}
        </>
      )}
    </div>
  );
}

function Week() {
  const numbers = useLatest<Numbers>("/api/numbers", 15_000);
  if (!numbers?.calls) return null;
  return (
    <section className="week">
      <h2>The last 7 days</h2>
      {week(numbers).map((line) => (
        <p key={line}>{line}</p>
      ))}
    </section>
  );
}

function ClinicSwitch() {
  const now = useLatest<Switches>("/api/clinic", 3000);
  const [asked, ask] = useState<number | null>(null);
  const is = now ? FAULTS.findIndex((f) => ("down" in f.set) === now.down && (now.down || f.set.fault === now.fault)) : -1;
  useEffect(() => {
    if (asked === is) ask(null);
  }, [asked, is]);
  async function choose(i: number) {
    ask(i);
    const headers = { "Content-Type": "application/json" };
    await fetch("/api/clinic", { method: "PUT", headers, body: JSON.stringify(FAULTS[i].set) }).catch(() => ask(null));
  }
  if (now === null) return <p className="note">The clinic’s system is not running.</p>;
  return (
    <fieldset disabled={!now}>
      <legend>Right now, the clinic’s system</legend>
      {FAULTS.map((f, i) => (
        <label key={f.name}>
          <input type="radio" name="fault" checked={(asked ?? is) === i} onChange={() => choose(i)} />
          {f.name}
        </label>
      ))}
    </fieldset>
  );
}
