"use client";

// A patient's own: appointments as the clinic's system holds them, the front desk's promises, and their calls.
// Yellow is the clinic's copy, pink the front desk's, white the caller's, as on the call page.

import { useState } from "react";
import { ask, callBack, canCancel, ended, when, type CallBack, type MyCall, type Visit, type Visits } from "../account";
import { NewPassword, Problem, Sure, Top, useAsk, useMe, Waiting } from "../kit";

export default function Mine() {
  const me = useMe("patient");
  if (!me) return <main className="slip note">Looking…</main>;
  return (
    <div className="board">
      <Top me={me} />
      <section className="copy clinic">
        <h2>Your appointments</h2>
        <p className="note">What the clinic’s own system holds, asked just now.</p>
        <Appointments />
      </section>
      <section className="copy staff">
        <h2>Call-backs</h2>
        <CallBacks />
      </section>
      <section className="copy caller">
        <h2>Your calls to the front desk</h2>
        <Calls />
      </section>
      <details className="copy caller">
        <summary>
          <h2>Change your password</h2>
        </summary>
        <NewPassword email={me.email} />
      </details>
    </div>
  );
}

function Appointments() {
  const [reply, again] = useAsk<Visits>("/api/patient/appointments");
  const [doing, setDoing] = useState<{ id?: number; problem?: string; done?: string }>({});
  async function cancel(v: Visit) {
    setDoing({ id: v.id });
    const r = await ask<{ cancelled: boolean }>(`/api/patient/appointments/${v.id}/cancel`, "POST");
    setDoing(r.ok ? { done: `Cancelled: ${v.doctor}, ${when(v.starts_at)}.` } : { problem: r.detail });
    again();
  }
  return (
    <Waiting reply={reply}>
      {({ upcoming, past }) => (
        <>
          {doing.done && <p role="status">{doing.done}</p>}
          <Problem text={doing.problem} />
          {upcoming.length === 0 ? (
            <p>You have no appointments coming up. Call the front desk to book one.</p>
          ) : (
            <ul className="list">
              {upcoming.map((v) => (
                <li key={v.id}>
                  <div>
                    <p className="big">{when(v.starts_at)}</p>
                    <p>{v.doctor}</p>
                  </div>
                  {canCancel(v, new Date()) ? (
                    <Sure label="Cancel" sure="Cancel this appointment?" doing={doing.id === v.id} onYes={() => cancel(v)} />
                  ) : (
                    <p className="note">Started</p>
                  )}
                </li>
              ))}
            </ul>
          )}
          {past.length > 0 && (
            <details>
              <summary>Past appointments ({past.length})</summary>
              <ul className="list">
                {past.map((v) => (
                  <li key={v.id}>
                    <p>
                      {when(v.starts_at)}, {v.doctor}
                    </p>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </Waiting>
  );
}

function CallBacks() {
  const [reply] = useAsk<CallBack[]>("/api/patient/call-backs");
  return (
    <Waiting reply={reply}>
      {(all) => {
        const open = all.filter((c) => !c.done_at);
        const done = all.filter((c) => c.done_at);
        return (
          <>
            {open.length === 0 && <p>You are not waiting for a call from the front desk.</p>}
            <ul className="list">
              {[...open, ...done].map((c) => (
                <li key={c.id} className={c.done_at ? "done" : undefined}>
                  <p>{callBack(c)}</p>
                  <p className="note">Asked on {when(c.asked_at)}</p>
                </li>
              ))}
            </ul>
          </>
        );
      }}
    </Waiting>
  );
}

function Calls() {
  const [reply] = useAsk<MyCall[]>("/api/patient/calls");
  return (
    <Waiting reply={reply}>
      {(calls) =>
        calls.length === 0 ? (
          <p>No calls yet in which the agent found you. A call shows up here once you have given your name and birth date.</p>
        ) : (
          <ul className="list">
            {calls.map((c) => (
              <li key={c.id}>
                <details>
                  <summary>
                    <span className="big">{when(c.started_at)}</span> · {ended(c, new Date())}
                  </summary>
                  {c.conversation.length === 0 ? (
                    <p className="note">What was said has been deleted.</p>
                  ) : (
                    <ol className="said">
                      {c.conversation.map((line, i) => (
                        <li key={i} className={line.who}>
                          <span className="who">{line.who === "agent" ? "Agent" : "You"}</span> {line.text}
                        </li>
                      ))}
                    </ol>
                  )}
                </details>
              </li>
            ))}
          </ul>
        )
      }
    </Waiting>
  );
}
