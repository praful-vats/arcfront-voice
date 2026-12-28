/* arcfront-voice browser client.
   Connects to a LiveKit room, plays the agent's audio, and renders the agent's live trace
   (sent on the data topic "arcfront.trace") as transcript, decisions, pipeline and metrics. */
(() => {
  "use strict";

  const TOPIC = "arcfront.trace";
  const cfg = window.ARCFRONT || {};
  const $ = (id) => document.getElementById(id);
  const els = {
    start: $("startBtn"), hang: $("hangBtn"), status: $("status"), state: $("stateText"),
    passcode: $("passcode"), transcript: $("transcript"), decisions: $("decisions"),
    turns: $("turnCount"), session: $("sessionInfo"), stages: $("stages"),
    mSlots: $("mSlots"), mBarge: $("mBarge"), mReply: $("mReply"), mAudio: $("mAudio"),
    mPhi: $("mPhi"), mModel: $("mModel"), queueFields: $("queueFields"),
    queueWithheld: $("queueWithheld"), queueNo: $("queueNo"), manualBtn: $("manualBtn"),
    manualUrl: $("manualUrl"), manualToken: $("manualToken"), exportBtn: $("exportBtn"),
  };
  const root = document.documentElement;
  const decoder = new TextDecoder();

  const counts = { slots: 0, barge: 0, phi: 0, model: 0, turns: 0 };
  let decisionLog = [];   // raw decision events for this call, for export
  let practiceName = "";
  // Fields kept in the export. Caller text and field values are never exported.
  const EXPORTED_DATA_KEYS = ["field", "fields_found", "barged", "trigger", "latency_ms"];
  let room = null;
  let stageTimers = {};

  // ---------- the orb: a canvas that reacts to the call ----------
  // It is driven by real events: agent state, the caller's microphone level, the agent's audio
  // level, decisions (the words inside), and barge-ins (a burst). Nothing is animated for show.
  const Orb = (() => {
    const canvas = $("orbCanvas");
    const ctx = canvas.getContext("2d");
    const capEl = $("orbCap");
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const motion = reduce ? 0.35 : 1;
    const PALETTE = {  // RGB per state
      idle: [150, 153, 158], connecting: [215, 219, 224], listening: [127, 209, 185],
      thinking: [155, 184, 255], speaking: [242, 197, 139], ended: [90, 92, 96],
    };
    const DEFAULT_CAP = {
      idle: "Press start to talk to the front desk.",
      connecting: "Setting up the line.",
      listening: "Go ahead. I'm listening.",
      thinking: "One moment.",
      ended: "Call ended. Start another whenever you like.",
    };
    let state = "idle", size = 280, dpr = 1;
    let color = PALETTE.idle.slice();
    let mic = null, agent = null, micLevel = 0, agentLevel = 0;
    let t = 0, last = performance.now(), burstAt = -1e9;

    function fit() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      size = canvas.clientWidth || 280;
      canvas.width = Math.round(size * dpr);
      canvas.height = Math.round(size * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    window.addEventListener("resize", fit);

    // A level meter (0..1) on a live audio track, via Web Audio. Silent if the browser refuses.
    function meterFor(track) {
      try {
        const AC = window.AudioContext || window.webkitAudioContext;
        const ac = new AC();
        if (ac.state === "suspended") ac.resume().catch(() => {});
        const analyser = ac.createAnalyser();
        analyser.fftSize = 512;
        ac.createMediaStreamSource(new MediaStream([track])).connect(analyser);
        return { analyser, buf: new Uint8Array(analyser.fftSize) };
      } catch (_) { return null; }
    }
    function read(m) {
      if (!m) return 0;
      m.analyser.getByteTimeDomainData(m.buf);
      let sum = 0;
      for (const v of m.buf) { const x = (v - 128) / 128; sum += x * x; }
      return Math.min(1, Math.sqrt(sum / m.buf.length) * 4.5);
    }

    function setState(s) {
      if (s === state) return;
      state = s;
      if (DEFAULT_CAP[s]) setCaption(DEFAULT_CAP[s]);
    }
    let capTimer = null;
    function setCaption(text) {
      if (!capEl || !text) return;
      capEl.classList.add("fade");
      clearTimeout(capTimer);
      capTimer = setTimeout(() => {
        capEl.textContent = text;
        capEl.classList.remove("fade");
      }, 180);
    }

    function draw(now) {
      const W = size, C = W / 2, R = W * 0.25;
      const target = PALETTE[state] || PALETTE.idle;
      for (let i = 0; i < 3; i++) color[i] += (target[i] - color[i]) * 0.08;
      const rgb = (a) => `rgba(${color[0] | 0},${color[1] | 0},${color[2] | 0},${a})`;
      ctx.clearRect(0, 0, W, W);

      // the disc: near black, one hairline edge
      const bg = ctx.createRadialGradient(C, C * 0.8, 4, C, C, C);
      bg.addColorStop(0, "#131518"); bg.addColorStop(1, "#060607");
      ctx.fillStyle = bg;
      ctx.beginPath(); ctx.arc(C, C, C - 1, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = "rgba(247,247,245,0.08)"; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(C, C, C - 1, 0, Math.PI * 2); ctx.stroke();

      // the core: small, breathes at rest, follows the voice when someone is talking
      const level = state === "listening" ? micLevel : state === "speaking" ? agentLevel : 0;
      let core = R * 0.5 * (1 + 0.04 * Math.sin(t * 1.3 * motion)) + R * 0.25 * level;
      if (state === "ended") core = R * 0.4;
      ctx.fillStyle = rgb(0.10);
      ctx.beginPath(); ctx.arc(C, C, core, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = rgb(state === "ended" ? 0.2 : 0.6); ctx.lineWidth = 1.2;
      ctx.beginPath(); ctx.arc(C, C, core, 0, Math.PI * 2); ctx.stroke();

      // the voice topography: contour rings that move with the voice (caller while listening,
      // agent while speaking). Flat rings when the level is quiet, so the shape is always there.
      if (state === "listening" || state === "speaking") {
        for (let k = 0; k < 3; k++) {
          const base = R * (1.02 + k * 0.24);
          const amp = (level * R * 0.42 + 0.6) * (1 - k * 0.22);
          ctx.strokeStyle = rgb(0.8 - k * 0.22); ctx.lineWidth = k === 0 ? 1.6 : 1;
          ctx.beginPath();
          for (let i = 0; i <= 140; i++) {
            const th = (i / 140) * Math.PI * 2;
            const wob = 0.55 * Math.sin(3 * th + 2.0 * t * motion + k)
                      + 0.3 * Math.sin(5 * th - 1.5 * t * motion - k)
                      + 0.15 * Math.sin(8 * th + 3.1 * t * motion);
            const r = base + amp * wob;
            const x = C + Math.cos(th) * r, y = C + Math.sin(th) * r;
            i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
          }
          ctx.closePath(); ctx.stroke();
        }
      } else {
        // at rest: one hairline ring
        ctx.strokeStyle = rgb(0.14); ctx.lineWidth = 1;
        ctx.beginPath(); ctx.arc(C, C, R * 1.25, 0, Math.PI * 2); ctx.stroke();
      }

      // thinking: one arc travels around the rest ring
      if (state === "thinking") {
        const a0 = t * 1.8 * motion;
        ctx.strokeStyle = rgb(0.9); ctx.lineWidth = 2; ctx.lineCap = "round";
        ctx.beginPath(); ctx.arc(C, C, R * 1.25, a0, a0 + 0.7); ctx.stroke();
        ctx.lineCap = "butt";
      }

      // connecting: one slow pulse from the core
      if (state === "connecting") {
        const ph = (t * 0.5 * motion) % 1;
        ctx.strokeStyle = rgb((1 - ph) * 0.4); ctx.lineWidth = 1;
        ctx.beginPath(); ctx.arc(C, C, R * (0.6 + ph * 0.8), 0, Math.PI * 2); ctx.stroke();
      }

      // barge-in: one ring runs outward and fades
      const age = (now - burstAt) / 700;
      if (age >= 0 && age <= 1) {
        ctx.strokeStyle = `rgba(247,247,245,${(1 - age) * 0.8})`; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(C, C, R * (1.1 + age * 0.9), 0, Math.PI * 2); ctx.stroke();
      }
    }

    function frame(now) {
      const dt = Math.min(64, now - last) / 1000; last = now; t += dt;
      const mT = state === "listening" ? read(mic) : 0;
      const aT = state === "speaking" ? read(agent) : 0;
      micLevel += (mT - micLevel) * 0.3;
      agentLevel += (aT - agentLevel) * 0.3;
      draw(now);
      requestAnimationFrame(frame);
    }

    fit();
    requestAnimationFrame(frame);
    return {
      setState,
      setCaption,
      burst() { burstAt = performance.now(); },
      attachAgent(track) { if (!agent) agent = meterFor(track); },
      attachMic(track) { if (track && !mic) mic = meterFor(track); },
    };
  })();

  // ---------- small helpers ----------
  const setStatus = (text, bad = false) => {
    els.status.textContent = text;
    els.status.className = bad ? "bad" : "";
  };
  const setAgentState = (s) => {
    const map = { idle: "idle", connecting: "connecting", listening: "listening",
                  thinking: "thinking", speaking: "speaking", ended: "ended", initializing: "connecting" };
    const mapped = map[s] || "connecting";
    root.dataset.state = mapped;
    Orb.setState(mapped);
    const labels = { idle: "Standby", connecting: "Connecting", listening: "Listening",
                     thinking: "Thinking", speaking: "Speaking", ended: "Call ended" };
    els.state.textContent = labels[mapped];
  };
  const clock = () => new Date().toLocaleTimeString([], { hour12: false });

  function lightStage(name, ms) {
    const li = els.stages.querySelector(`[data-stage="${name}"]`);
    if (!li) return;
    li.classList.add("on");
    if (ms !== undefined) li.querySelector("[data-ms]").textContent = `${ms} ms`;
    clearTimeout(stageTimers[name]);
    stageTimers[name] = setTimeout(() => li.classList.remove("on"), 2600);
  }

  function addTranscript(role, text) {
    const empty = els.transcript.querySelector(".empty");
    if (empty) empty.remove();
    const row = document.createElement("div");
    row.className = `line ${role}`;
    const who = document.createElement("div");
    who.className = "who";
    who.textContent = role === "agent" ? "Front desk" : "You";
    const body = document.createElement("div");
    body.textContent = text;
    row.append(who, body);
    els.transcript.appendChild(row);
    els.transcript.scrollTop = els.transcript.scrollHeight;
  }

  const TAG_LABEL = {
    turn_caller: "caller", turn_agent: "agent", slot: "captured", question: "next",
    reask: "re-ask", extraction: "extract", fallback: "fallback", guardrail: "guardrail",
    escalation: "escalate", handoff: "handoff", barge_in: "barge-in",
    booking_request: "request", session: "session",
  };

  function addDecision(ev) {
    const empty = els.decisions.querySelector(".empty");
    if (empty) empty.remove();
    const row = document.createElement("div");
    row.className = "decision";
    const tag = document.createElement("div");
    tag.className = `tag tag-${ev.kind}`;
    tag.textContent = TAG_LABEL[ev.kind] || ev.kind;
    const body = document.createElement("div");
    const why = document.createElement("div");
    why.className = "why";
    why.textContent = ev.why || "";
    const meta = document.createElement("div");
    meta.className = "meta";
    const bits = [clock()];
    const d = ev.data || {};
    if (d.field) bits.push(`field: ${d.field}`);
    if (d.fields_found) bits.push(`found: ${d.fields_found.join(", ") || "none"}`);
    if (d.latency_ms !== undefined) bits.push(`${d.latency_ms} ms`);
    if (d.trigger) bits.push(`trigger: ${d.trigger}`);
    meta.textContent = bits.join("  ·  ");
    body.append(why, meta);
    row.append(tag, body);
    els.decisions.appendChild(row);
    els.decisions.scrollTop = els.decisions.scrollHeight;
  }

  let bookingCount = 0;
  function showQueue(kind, data) {
    root.dataset.queue = "on";
    els.queueNo.textContent = kind === "booking_request"
      ? `No. ${String(++bookingCount).padStart(3, "0")}` : "No. TRIAGE";
    els.queueFields.innerHTML = "";
    const add = (k, v) => {
      const dt = document.createElement("dt"); dt.textContent = k;
      const dd = document.createElement("dd"); dd.textContent = v;
      els.queueFields.append(dt, dd);
    };
    if (kind === "booking_request") {
      add("Kind", "booking request (needs confirmation)");
      add("Staff receive", (data.staff_receives || []).join(", ") || "—");
      els.queueWithheld.textContent = data.withheld && data.withheld.length
        ? `Withheld from staff: ${data.withheld.join(", ")}` : "";
    } else {
      add("Kind", "escalation to triage");
      add("Staff receive", "patient name and reason only");
      els.queueWithheld.textContent = "Caller is transferred to a human.";
    }
  }

  // ---------- trace handling ----------
  const ORB_LINE = {
    turn_caller: "Heard you. Checking the answer.",
    slot: "Got it. Noted.",
    question: "Asking the next question.",
    reask: "Asking that again in new words.",
    extraction: "Reading what you said.",
    fallback: "Using the scripted reply.",
    guardrail: "Hid personal details from the record.",
    escalation: "Passing you to a person.",
    handoff: "Connecting you to a person.",
    booking_request: "Request sent to the front desk.",
    barge_in: "You cut in. Stopped and listening.",
  };
  function handleDecision(ev) {
    decisionLog.push(ev);
    if (ORB_LINE[ev.kind]) Orb.setCaption(ORB_LINE[ev.kind]);
    if (ev.kind === "barge_in") Orb.burst();
    els.exportBtn.disabled = false;
    addDecision(ev);
    els.turns.textContent = `${counts.turns} turns`;
    switch (ev.kind) {
      case "turn_caller":
        counts.turns += 1;
        els.turns.textContent = `${counts.turns} turns`;
        lightStage("vad"); lightStage("stt");
        break;
      case "slot":
        counts.slots += 1; els.mSlots.innerHTML = `${counts.slots}<small>/ 4</small>`;
        lightStage("policy");
        break;
      case "barge_in":
        counts.barge += 1; els.mBarge.textContent = counts.barge;
        lightStage("tts");
        break;
      case "guardrail":
        counts.phi += 1; els.mPhi.textContent = counts.phi;
        lightStage("guard");
        break;
      case "extraction":
        counts.model += 1; els.mModel.textContent = counts.model;
        lightStage("extract", ev.data && ev.data.latency_ms);
        break;
      case "fallback":
        // A failed model call is still a model call. Count the attempt, so "Model calls" is never 0 by mistake.
        if (ev.data && ev.data.model_attempted) { counts.model += 1; els.mModel.textContent = counts.model; }
        lightStage("extract");
        break;
      case "question": case "reask":
        lightStage("policy");
        break;
      case "escalation": case "handoff":
        lightStage("guard"); lightStage("policy");
        break;
      case "booking_request":
        lightStage("policy"); showQueue("booking_request", ev.data || {});
        break;
      default:
        break;
    }
    if (ev.kind === "handoff") showQueue("escalation", {});
  }

  function handleTrace(msg) {
    switch (msg.type) {
      case "session":
        practiceName = msg.practice || "";
        els.session.textContent = `${msg.practice} · ${msg.language}`;
        break;
      case "state":
        if (msg.agent) setAgentState(msg.agent === "ended" ? "ended" : msg.agent);
        break;
      case "transcript":
        if (msg.role === "agent" || msg.role === "caller") addTranscript(msg.role, msg.text);
        break;
      case "decision":
        handleDecision(msg);
        break;
      case "latency":
        if (msg.stage === "reply_ready") els.mReply.innerHTML = `${msg.ms}<small>ms</small>`;
        if (msg.stage === "first_audio") els.mAudio.innerHTML = `${msg.ms}<small>ms</small>`;
        break;
      default:
        break;
    }
  }

  // ---------- connection ----------
  async function join(url, token) {
    if (room) { try { await room.disconnect(); } catch (_) {} }
    room = new LivekitClient.Room({ adaptiveStream: true, dynacast: true });

    room.on(LivekitClient.RoomEvent.TrackSubscribed, (track) => {
      if (track.kind === LivekitClient.Track.Kind.Audio) {
        Orb.attachAgent(track.mediaStreamTrack);
        const el = track.attach();
        el.dataset.agent = "1";
        document.body.appendChild(el);
      }
    });
    room.on(LivekitClient.RoomEvent.DataReceived, (payload, _participant, _kind, topic) => {
      if (topic !== TOPIC) return;
      try { handleTrace(JSON.parse(decoder.decode(payload))); } catch (_) {}
    });
    room.on(LivekitClient.RoomEvent.Disconnected, () => {
      document.querySelectorAll("audio[data-agent]").forEach((e) => e.remove());
      setAgentState("ended");
      setStatus("Call ended. Start another whenever you like.");
      els.start.disabled = false; els.hang.disabled = true;
    });

    decisionLog = [];
    els.exportBtn.disabled = true;
    setAgentState("connecting");
    setStatus("Connecting…");
    await room.connect(url, token);
    await room.localParticipant.setMicrophoneEnabled(true);
    const micPub = room.localParticipant.getTrackPublication(LivekitClient.Track.Source.Microphone);
    Orb.attachMic(micPub && micPub.track && micPub.track.mediaStreamTrack);
    setAgentState("connecting");
    Orb.setCaption("Connected. The front desk is about to speak.");
    setStatus("Connected. The front desk will greet you in a moment.");
    els.start.disabled = true; els.hang.disabled = false;
  }

  async function startFromServer() {
    const server = (cfg.tokenServer || "").replace(/\/+$/, "");
    const passcode = els.passcode.value;
    if (!server) { setStatus("No token server configured. Use the developer section.", true); return; }
    if (!passcode) { setStatus("Enter the demo passcode.", true); return; }
    setStatus("Requesting a session…");
    try {
      const r = await fetch(server + "/api/livekit/token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ passcode }),
      });
      if (r.status === 401) throw new Error("Wrong passcode.");
      if (r.status === 429) throw new Error("Too many sessions this hour. Try later.");
      if (!r.ok) throw new Error(`Server error ${r.status}.`);
      const data = await r.json();
      await join(data.url, data.token);
    } catch (e) {
      setStatus(e.message || "Could not connect.", true);
    }
  }

  // Mirrors arcfront_voice/runtime/decision_export.py: one record per decision, situation -> decision -> outcome.
  function exportTrace() {
    const callId = Math.random().toString(16).slice(2, 14);
    const n = decisionLog.length;
    const lines = decisionLog.map((ev, i) => {
      const data = {};
      const src = ev.data || {};
      EXPORTED_DATA_KEYS.forEach((k) => { if (k in src) data[k] = src[k]; });
      return JSON.stringify({
        schema: "arcfront.decision/v1",
        call_id: callId,
        practice: practiceName || null,
        seq: i,
        ts: ev.ts ? new Date(ev.ts * 1000).toISOString() : null,
        situation: i ? decisionLog[i - 1].kind : "call_start",
        decision: ev.kind,
        reason: ev.why || "",
        data,
        outcome: i + 1 < n ? decisionLog[i + 1].kind : "call_end",
      });
    });
    const blob = new Blob([lines.join("\n") + "\n"], { type: "application/x-ndjson" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `arcfront-trace-${callId}.jsonl`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  els.exportBtn.addEventListener("click", exportTrace);

  els.start.addEventListener("click", startFromServer);
  els.passcode.addEventListener("keydown", (e) => { if (e.key === "Enter") startFromServer(); });
  els.hang.addEventListener("click", async () => { if (room) await room.disconnect(); });
  els.manualBtn.addEventListener("click", async () => {
    try {
      await join(els.manualUrl.value.trim(), els.manualToken.value.trim());
    } catch (e) {
      setStatus(e.message || "Could not connect.", true);
    }
  });

  setAgentState("idle");
})();
