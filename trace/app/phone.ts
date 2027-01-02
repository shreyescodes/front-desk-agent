// A telephone in the browser: plain WebRTC to the bot. No library, and no script from anybody else's server, which is
// what the framework's own test page needs. The back office introduces the two, and decides whether they may talk.

export type Line = { hangUp: () => void };

const message = (type: string, data: object) => JSON.stringify({ label: "rtvi-ai", type, id: type, data });

export async function dial(ended: () => void, connected: (callId: string) => void): Promise<Line> {
  const mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  const relays = await fetch("/api/relays").then((reply) => (reply.ok ? reply.json() : []), () => []);
  const pc = new RTCPeerConnection({ iceServers: relays });
  const speaker = new Audio();
  let pinging: ReturnType<typeof setInterval> | undefined;
  let over = false;

  function hangUp() {
    if (over) return;
    over = true;
    clearInterval(pinging);
    mic.getTracks().forEach((track) => track.stop());
    speaker.srcObject = null;
    pc.close();
    ended();
  }

  try {
    mic.getAudioTracks().forEach((track) => pc.addTrack(track, mic));
    pc.ontrack = ({ track }) => {
      speaker.srcObject = new MediaStream([track]);
      speaker.play().catch(() => {});
    };
    pc.onconnectionstatechange = () => ["failed", "disconnected", "closed"].includes(pc.connectionState) && hangUp();
    const wire = pc.createDataChannel("chat");
    wire.onclose = hangUp;
    wire.onopen = () => {
      wire.send(message("client-ready", { version: "2.5.0", about: { library: "frontdesk-trace" } }));
      pinging = setInterval(() => wire.readyState === "open" && wire.send("ping"), 1000);
    };
    await pc.setLocalDescription(await pc.createOffer());
    await gathered(pc);
    const { sdp, type } = pc.localDescription!;
    const headers = { "Content-Type": "application/json" };
    const reply = await fetch("/api/calls", { method: "POST", headers, body: JSON.stringify({ sdp, type }) });
    if (!reply.ok) throw new Error((await reply.json().catch(() => null))?.detail ?? "The agent did not pick up. Try again in a minute.");
    const answer = await reply.json();
    await pc.setRemoteDescription(answer);
    if (!over) connected(answer.call);
  } catch (problem) {
    hangUp();
    throw problem;
  }
  return { hangUp };
}

/** Waiting for all the addresses costs half a second at most, and saves a protocol. */
function gathered(pc: RTCPeerConnection): Promise<void> {
  if (pc.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((done) => {
    pc.addEventListener("icegatheringstatechange", () => pc.iceGatheringState === "complete" && done());
    setTimeout(done, 2000);
  });
}
