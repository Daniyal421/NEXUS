// NEXUS phone app. Talks to NEXUS on your laptop over one WebSocket (/ws), using the same
// messages as the desktop sidebar. Everything is built with textContent: text from NEXUS,
// files or web pages is never inserted as HTML.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const TOKEN_KEY = "nexus.token", DEVICE_KEY = "nexus.device";
const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

const S = {
  ws: null, authed: false, retry: 0, state: "idle", mode: "", streaming: null, stepsLine: null,
  agents: [], schedules: [], library: [], approval: null, sys: null, away: { on: false }, device: null,
  canApprove: false, page: "chat", rec: null, uploads: [], uploading: null, pending: [],
};

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
}
function svg(path) {
  const ns = "http://www.w3.org/2000/svg";
  const s = document.createElementNS(ns, "svg"); s.setAttribute("viewBox", "0 0 24 24");
  const p = document.createElementNS(ns, "path"); p.setAttribute("d", path); s.appendChild(p); return s;
}
function toast(text, kind = "info", ms = 3800) {
  const t = el("div", `toast ${kind}`, text);
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), ms);
  if (navigator.vibrate && kind === "error") navigator.vibrate(30);
}
function now() { return new Date().toTimeString().slice(0, 5); }
function haptic() { if (navigator.vibrate) navigator.vibrate(8); }

// ── connection ────────────────────────────────────────────────────────
function connect() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  S.ws = ws;
  ws.onopen = () => {
    const token = localStorage.getItem(TOKEN_KEY);
    const pair = S.pending.shift();
    if (pair) ws.send(JSON.stringify({ t: "pair", code: pair.code, name: pair.name }));
    // No token here? Still ask: NEXUS also knows this phone by its "remember" cookie, which
    // survives iOS clearing the app's storage.
    else ws.send(JSON.stringify({ t: "auth", token: token || "" }));
  };
  ws.onmessage = (e) => { try { handle(JSON.parse(e.data)); } catch (err) { console.error(err); } };
  ws.onclose = (e) => {
    S.authed = false;
    if (!$("#pair").hidden && !S.pending.length) return;  // waiting for a pairing code
    if (e.code === 4003) { forgetPairing(); showPair("This phone was unpaired on the laptop."); return; }
    if (e.code === 4001) { showPair(); return; }  // the auth_failed / pair_failed message said why
    // Anything else (laptop asleep, NEXUS restarting, no signal) keeps the pairing and retries.
    $("#offline-bar").hidden = $("#app").hidden;
    setTimeout(connect, Math.min(8000, 600 * 2 ** S.retry++));
  };
}
// Keep a copy of the pairing as a long-lived HttpOnly cookie (set by NEXUS, renewed each start).
function rememberPairing(token) {
  fetch("/remember", { headers: { "X-Nexus-Token": token }, cache: "no-store", credentials: "same-origin" }).catch(() => {});
}
function forgetPairing() {
  localStorage.removeItem(TOKEN_KEY);
  fetch("/forget", { cache: "no-store", credentials: "same-origin" }).catch(() => {});
}
function send(msg) {
  if (S.ws && S.ws.readyState === 1 && S.authed) { S.ws.send(JSON.stringify(msg)); return true; }
  toast("Not connected to the laptop yet", "warning"); return false;
}
function cmd(name, extra = {}) { return send({ cmd: name, ...extra }); }

// ── pairing ───────────────────────────────────────────────────────────
function showPair(error = "") {
  $("#app").hidden = true; $("#pair").hidden = false;
  const code = new URLSearchParams(location.hash.slice(1)).get("pair") || "";
  if (code) $("#pair-code").value = code;
  // In Safari (not the Home Screen app), suggest installing first: Home Screen apps keep their own storage.
  const install = !!code && !standalone && /iPhone|iPad/.test(navigator.userAgent);
  $("#pair-install").hidden = !install;
  $("#pair-code-show").textContent = code;
  $("#pair-intro").textContent = install ? "Add NEXUS to your Home Screen, then pair it there." : "Connect this phone to NEXUS on your laptop.";
  $("#pair-error").textContent = error;
}
$("#pair-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const code = $("#pair-code").value.trim(), name = $("#pair-name").value.trim() || "iPhone";
  if (!code) return;
  $("#pair-error").textContent = "";
  S.pending.push({ code, name });
  if (S.ws && S.ws.readyState <= 1) S.ws.close(); else connect();
});

// ── messages from NEXUS ───────────────────────────────────────────────
function handle(m) {
  switch (m.t) {
    case "paired":
      localStorage.setItem(TOKEN_KEY, m.token);
      localStorage.setItem(DEVICE_KEY, JSON.stringify(m.device));
      rememberPairing(m.token);
      history.replaceState(null, "", "/");
      toast(`Paired as “${m.device.name}”`, "success");
      break;
    case "pair_failed": showPair(m.text || "That code didn't work"); break;
    case "auth_failed": {
      const had = !!localStorage.getItem(TOKEN_KEY);
      forgetPairing(); showPair(had ? "This phone isn't paired any more. Pair it again." : "");
      break;
    }
    case "authed":
      S.authed = true; S.retry = 0; S.device = m.device; S.canApprove = !!m.device.canApprove;
      if (localStorage.getItem(TOKEN_KEY)) rememberPairing(localStorage.getItem(TOKEN_KEY));
      applyTheme(m.theme || {});
      $("#name").textContent = m.name || "NEXUS";
      $("#device").textContent = m.device.name;
      $("#pair").hidden = true; $("#app").hidden = false; $("#offline-bar").hidden = true;
      flushUploads();
      break;
    case "hello": hello(m); break;
    case "state": setState(m.state, m.detail); break;
    case "mode": setMode(m.mode); break;
    case "user": addUser(m.text, m.modality, m.time); break;
    case "chunk": chunk(m.text); break;
    case "retract": if (S.streaming) { S.streaming.remove(); S.streaming = null; } break;
    case "reply": reply(m); break;
    case "proactive": proactive(m); break;
    case "tool": tool(m); break;
    case "approval": showApproval(m); break;
    case "approval_done": if (S.approval && S.approval.id === m.id) hideApproval(); break;
    case "heard": if (m.final !== undefined) heard(m.text); break;
    case "transcribing": setStatus("Transcribing…"); break;
    case "audio": playVoice(m); break;
    case "toast": toast(m.text, m.kind); break;
    case "agent": mergeAgent(m.run); break;
    case "agents": S.agents = m.runs || []; renderAgents(); break;
    case "agent_schedules": S.schedules = m.items || []; renderAgents(); break;
    case "library": S.library = m.items || []; renderLibrary(); break;
    case "library_search": renderLibrary(m.items || []); break;
    case "library_used": if (S.streaming || S.lastNexus) addUsed(m.items); break;
    case "uploaded": toast(`Added “${m.title}” to memory, indexing on the laptop`, "success"); nextUpload(); break;
    case "upload_failed": toast(m.text, "error", 5000); nextUpload(); break;
    case "sys": sys(m); break;
    case "away": S.away = m; renderAway(); break;
    case "models": if (m.active) $("#model").textContent = m.active; break;
    case "cleared": $("#messages").replaceChildren(); emptyState(); break;
  }
}

function applyTheme(t) {
  const r = document.documentElement.style;
  if (t.accent) r.setProperty("--accent", t.accent);
  if (t.accent2) r.setProperty("--accent2", t.accent2);
  if (t.accent3) r.setProperty("--accent3", t.accent3);
}

function hello(m) {
  setState(m.state, m.detail); setMode(m.mode);
  $("#model").textContent = m.model || "–";
  $("#version").textContent = m.version || "–";
  $("#mode-seg").hidden = !m.cuteEnabled;
  const box = $("#messages"); box.replaceChildren(); S.streaming = null; S.stepsLine = null;
  (m.conversation || []).slice(-40).forEach((c) => c.role === "user" ? addUser(c.text, "text", c.time, true) : addNexus(c.text, c.time));
  if (!box.children.length) emptyState();
  scrollDown(true);
  S.agents = m.agents || []; S.schedules = m.agentSchedules || []; renderAgents();
  S.library = m.library || []; renderLibrary();
  if (m.approval) showApproval(m.approval); else hideApproval();
  if (m.away) { S.away = m.away; renderAway(); }
}

const STATE_TEXT = { idle: "Ready", listening: "Listening", thinking: "Thinking…", working: "Working…", speaking: "Speaking", error: "Something went wrong" };
function setState(state, detail) {
  S.state = state || "idle"; document.body.dataset.state = S.state;
  setStatus(detail && S.state !== "idle" ? detail : (STATE_TEXT[S.state] || S.state));
}
function setStatus(text) {
  const away = S.away && S.away.on ? "Away mode · " : "";
  $("#status").textContent = away + text;
}
function setMode(mode) {
  S.mode = mode || ""; $("#mode-pill").textContent = mode === "cute" ? "cute" : "";
  document.querySelectorAll("#mode-seg button").forEach((b) => b.classList.toggle("on", b.dataset.mode === (mode || "normal")));
}

// ── chat ──────────────────────────────────────────────────────────────
function scrollDown(force = false) {
  const box = $("#messages");
  if (force || box.scrollHeight - box.scrollTop - box.clientHeight < 160) box.scrollTop = box.scrollHeight;
}
function clearEmpty() { const e = $("#messages .empty"); if (e) e.remove(); }
function emptyState() {
  const e = el("div", "empty");
  const orb = el("div", "orb"); orb.appendChild(el("span")); e.appendChild(orb);
  e.appendChild(el("b", "", "Hi, I'm here."));
  e.appendChild(el("div", "", "Type, or hold the mic and talk. I'm running on your laptop."));
  const sug = el("div", "suggest");
  ["What's my laptop doing?", "Summarise my notifications", "What's on today?", "Go into away mode"].forEach((q) => {
    const b = el("button", "", q); b.onclick = () => submit(q); sug.appendChild(b);
  });
  e.appendChild(sug); $("#messages").appendChild(e);
}
function addUser(text, modality, time, quiet) {
  clearEmpty(); S.stepsLine = null;
  const b = el("div", "msg user");
  if (modality === "voice") b.appendChild(el("span", "voice-tag", "🎙"));
  b.appendChild(document.createTextNode(text));
  b.appendChild(el("span", "meta", time || now()));
  $("#messages").appendChild(b); scrollDown(!quiet);
}
function addNexus(text, time, cls = "") {
  clearEmpty();
  const b = el("div", `msg nexus ${cls}`.trim());
  b.appendChild(document.createTextNode(text));
  b.appendChild(el("span", "meta", time || now()));
  $("#messages").appendChild(b); S.lastNexus = b; scrollDown(); return b;
}
function chunk(text) {
  clearEmpty();
  if (!S.streaming) {
    S.streaming = el("div", "msg nexus streaming"); S.streaming._text = "";
    $("#messages").appendChild(S.streaming);
  }
  S.streaming._text += text; S.streaming.textContent = S.streaming._text; scrollDown();
}
function reply(m) {
  const text = m.text || (S.streaming ? S.streaming._text : "");
  if (S.streaming) S.streaming.remove();
  S.streaming = null; S.stepsLine = null;
  if (text) addNexus(text, m.time, m.ok === false ? "error" : "");
}
function proactive(m) {
  addNexus(m.text, m.time, "proactive");
  if (document.hidden && "Notification" in window && Notification.permission === "granted")
    try { new Notification("NEXUS", { body: m.text, tag: "nexus" }); } catch (e) {}
  if (S.page !== "chat") toast(m.text, m.urgent ? "warning" : "info", 6000);
}
function tool(m) {
  clearEmpty();
  if (!S.stepsLine) { S.stepsLine = el("div", "steps-line"); $("#messages").appendChild(S.stepsLine); }
  let c = [...S.stepsLine.children].find((x) => x._tool === m.tool && x.classList.contains("started"));
  if (!c) { c = el("span", "chip"); c._tool = m.tool; S.stepsLine.appendChild(c); }
  c.className = `chip ${m.phase}`; c.textContent = m.summary || m.tool;
  if (S.streaming) $("#messages").appendChild(S.streaming);
  scrollDown();
}
function addUsed(items) {
  if (!items || !items.length) return;
  const line = el("div", "steps-line"); line.appendChild(el("span", "chip completed", "📎 " + items.slice(0, 3).join(", ")));
  $("#messages").appendChild(line); scrollDown();
}
function heard(text) {
  if (!text) { setStatus("Didn't catch that"); toast("I didn't catch that. Try again a little closer.", "info"); }
}
function submit(text) {
  text = (text || "").trim(); if (!text) return;
  if (cmd("submit", { text })) { $("#input").value = ""; autosize(); haptic(); }
}

const input = $("#input");
function autosize() {
  input.style.height = "40px";
  if (input.value) input.style.height = Math.max(40, Math.min(120, input.scrollHeight)) + "px";
  input.style.overflowY = input.scrollHeight > 120 ? "auto" : "hidden";
  $("#send").disabled = !input.value.trim();
}
input.addEventListener("input", autosize);
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(input.value); } });
$("#composer").addEventListener("submit", (e) => { e.preventDefault(); submit(input.value); });
$("#new-chat").onclick = () => { cmd("new"); haptic(); };
autosize();

// ── approvals (only from a phone allowed to approve; every answer is logged on the laptop) ──
function showApproval(a) {
  S.approval = a; const box = $("#approval"); box.replaceChildren();
  box.appendChild(el("div", "a-title", a.summary || a.tool));
  if (a.reason) box.appendChild(el("div", "a-reason", a.reason));
  if (a.preview) box.appendChild(el("pre", "", a.preview));
  if (S.canApprove) {
    const row = el("div", "row");
    const no = el("button", "ghost", "Don't"), yes = el("button", "primary allow", "Allow");
    no.onclick = () => { cmd("approve", { id: a.id, approved: false }); hideApproval(); };
    yes.onclick = () => { cmd("approve", { id: a.id, approved: true }); hideApproval(); haptic(); };
    row.append(no, yes); box.appendChild(row);
  } else box.appendChild(el("div", "a-reason", "Answer this on the laptop (approvals from this phone are off)."));
  box.hidden = false;
  if (S.page !== "chat") toast("NEXUS needs your OK: open Chat", "warning", 6000);
  if (navigator.vibrate) navigator.vibrate([20, 60, 20]);
}
function hideApproval() { S.approval = null; $("#approval").hidden = true; }

// ── voice from the phone's microphone: 16 kHz mono PCM, transcribed on the laptop ──
const voice = $("#voice");
let audioUnlocked = false;
function unlockAudio() {  // iOS plays audio later only if an element was started from a tap
  if (audioUnlocked) return; audioUnlocked = true;
  voice.src = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=";
  voice.play().catch(() => {});
}
function playVoice(m) {
  const bytes = Uint8Array.from(atob(m.data), (c) => c.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: m.mime || "audio/wav" }));
  voice.src = url; voice.play().catch(() => {}); voice.onended = () => URL.revokeObjectURL(url);
}

async function startTalking() {
  if (S.rec || !S.authed) return;
  unlockAudio(); haptic();
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
  } catch (e) { toast("Allow the microphone for NEXUS in Settings to talk to it", "error", 5000); return; }
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const ratio = ctx.sampleRate / 16000; let carry = 0;
  const bars = [...document.querySelectorAll("#talking .wave i")];
  S.rec = { stream, ctx, src, proc, started: Date.now() };
  S.ws.send(JSON.stringify({ t: "audio_start", rate: 16000 }));
  proc.onaudioprocess = (ev) => {
    if (!S.rec) return;
    const x = ev.inputBuffer.getChannelData(0);
    const n = Math.floor((x.length - carry) / ratio); const out = new Int16Array(Math.max(0, n));
    let peak = 0;
    for (let i = 0; i < n; i++) {
      const v = Math.max(-1, Math.min(1, x[Math.floor(carry + i * ratio)] || 0));
      out[i] = v * 32767; peak = Math.max(peak, Math.abs(v));
    }
    carry = (carry + n * ratio) - x.length; if (carry < 0) carry = 0;
    if (S.ws.readyState === 1) S.ws.send(out.buffer);
    bars.forEach((b, i) => { b.style.height = `${20 + Math.min(80, peak * 160 * (0.6 + ((i * 37) % 5) / 6))}%`; });
  };
  src.connect(proc); proc.connect(ctx.destination);
  document.body.classList.add("listening"); $("#mic").classList.add("on"); $("#talking").hidden = false;
}
function stopTalking(cancel = false) {
  const r = S.rec; if (!r) return; S.rec = null;
  r.proc.disconnect(); r.src.disconnect(); r.stream.getTracks().forEach((t) => t.stop()); r.ctx.close();
  document.body.classList.remove("listening"); $("#mic").classList.remove("on"); $("#talking").hidden = true;
  const short = Date.now() - r.started < 350;
  S.ws.send(JSON.stringify({ t: cancel || short ? "audio_cancel" : "audio_end" }));
  if (short && !cancel) toast("Hold the mic while you talk", "info");
  else if (!cancel) setStatus("Sending…");
}
const mic = $("#mic");
mic.addEventListener("pointerdown", (e) => { e.preventDefault(); mic.setPointerCapture(e.pointerId); startTalking(); });
mic.addEventListener("pointerup", () => stopTalking());
mic.addEventListener("pointercancel", () => stopTalking(true));
mic.addEventListener("contextmenu", (e) => e.preventDefault());

// ── agents ────────────────────────────────────────────────────────────
function mergeAgent(run) {
  if (!run) return;
  const i = S.agents.findIndex((r) => r.id === run.id);
  const was = i >= 0 ? S.agents[i].state : "";
  if (i >= 0) S.agents[i] = run; else S.agents.unshift(run);
  if (["done", "failed"].includes(run.state) && was !== run.state && S.page !== "agents")
    toast(`Agent ${run.state === "done" ? "finished" : "failed"}: ${run.goal.slice(0, 80)}`, run.state === "done" ? "success" : "error", 6000);
  renderAgents();
}
function renderAgents() {
  const box = $("#agents"); box.replaceChildren();
  const active = S.agents.filter((r) => ["planning", "running", "paused"].includes(r.state)).length;
  $("#agents-badge").hidden = !active; $("#agents-badge").textContent = active;
  if (!S.agents.length) box.appendChild(el("div", "empty", "No agents yet. Give one a goal and it plans, works through the steps and reports back, even while you're away."));
  S.agents.slice(0, 10).forEach((r, idx) => {
    const finished = ["done", "failed", "stopped"].includes(r.state) && idx > 0;  // older finished runs fold up
    const c = el("div", `agent glass${finished ? " finished" : ""}${S.openAgents && S.openAgents.has(r.id) ? " open" : ""}`);
    if (finished) c.onclick = (e) => {
      if (e.target.closest("button, details")) return;
      S.openAgents = S.openAgents || new Set();
      S.openAgents.has(r.id) ? S.openAgents.delete(r.id) : S.openAgents.add(r.id);
      c.classList.toggle("open");
    };
    const head = el("div", "agent-head");
    head.append(el("div", "agent-goal", r.goal), el("span", `state ${r.state}`, r.state));
    c.appendChild(head);
    if (r.steps && r.steps.length) {
      const ul = el("ul", "agent-steps");
      r.steps.forEach((s) => ul.appendChild(el("li", s.state, s.text)));
      c.appendChild(ul);
    }
    if (r.report) c.appendChild(el("div", "agent-report", r.report));
    const acts = el("div", "agent-actions");
    const btn = (label, action) => { const b = el("button", "", label); b.onclick = () => { cmd("agent", { action, id: r.id }); haptic(); }; acts.appendChild(b); };
    if (r.state === "running" || r.state === "planning") { btn("Pause", "pause"); btn("Stop", "stop"); }
    if (r.state === "paused") { btn("Resume", "resume"); btn("Stop", "stop"); }
    if (acts.children.length) c.appendChild(acts);
    if (r.log && r.log.length) {
      const d = el("details", "log"); d.appendChild(el("summary", "", `Log (${r.log.length})`));
      r.log.slice(-25).forEach((l) => d.appendChild(el("div", "", `${new Date(l.t * 1000).toTimeString().slice(0, 5)}  ${l.text}`)));
      c.appendChild(d);
    }
    box.appendChild(c);
  });
  const sb = $("#schedules"); sb.replaceChildren(); $("#sched-title").hidden = !S.schedules.length;
  S.schedules.forEach((x) => {
    const it = el("div", "item glass");
    it.appendChild(el("div", "ic", "⏱"));
    const body = el("div", "body"); body.append(el("div", "t", x.goal), el("div", "d", x.text || "")); it.appendChild(body);
    const del = el("button"); del.appendChild(svg("M6 7h12M9 7V5h6v2M8 7l1 12h6l1-12")); del.setAttribute("aria-label", "Remove");
    del.onclick = () => cmd("agent", { action: "unschedule", id: x.id }); it.appendChild(del);
    sb.appendChild(it);
  });
}
$("#agent-form").addEventListener("submit", (e) => {
  e.preventDefault(); const g = $("#agent-goal").value.trim();
  if (g.length < 5) { toast("Describe the goal in a few words", "info"); return; }
  if (cmd("agent", { action: "start", goal: g })) { $("#agent-goal").value = ""; haptic(); toast("Agent started", "success"); }
});

// ── memory ────────────────────────────────────────────────────────────
const KIND_ICON = { pdf: "📄", image: "🖼", note: "📝", docx: "📃", xlsx: "📊", csv: "📊", text: "📃", markdown: "📃" };
function renderLibrary(items) {
  const list = items || S.library, box = $("#library"); box.replaceChildren();
  if (!list.length) { box.appendChild(el("div", "empty", items ? "Nothing matches." : "Nothing here yet. Add a photo, a PDF or a note, and NEXUS can answer from it.")); return; }
  list.forEach((i) => {
    const it = el("div", `item glass ${i.enabled ? "" : "off"}`);
    it.appendChild(el("div", "ic", KIND_ICON[i.kind] || "📎"));
    const body = el("div", "body");
    const kb = i.size ? `${Math.max(1, Math.round(i.size / 1024))} KB · ` : "";
    body.append(el("div", "t", i.title), el("div", "d", `${kb}${i.status === "ready" ? (i.created_at || "").slice(0, 10) : i.status}`));
    it.appendChild(body);
    const tog = el("button"); tog.appendChild(svg(i.enabled ? "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z" : "M3 3l18 18M10.6 6.1A10 10 0 0 1 12 6c6 0 10 6 10 6a17 17 0 0 1-3.1 3.7M6.6 6.6A17 17 0 0 0 2 12s4 7 10 7a9.6 9.6 0 0 0 5.4-1.6"));
    tog.setAttribute("aria-label", i.enabled ? "Don't use" : "Use"); tog.onclick = () => cmd("library", { action: "toggle", id: i.id, enabled: !i.enabled });
    const del = el("button"); del.appendChild(svg("M6 7h12M9 7V5h6v2M8 7l1 12h6l1-12")); del.setAttribute("aria-label", "Delete");
    del.onclick = () => { if (confirm(`Delete “${i.title}” from memory?`)) cmd("library", { action: "delete", id: i.id }); };
    it.append(tog, del); box.appendChild(it);
  });
}
let searchTimer;
$("#lib-search").addEventListener("input", (e) => {
  clearTimeout(searchTimer); const q = e.target.value.trim();
  searchTimer = setTimeout(() => q ? cmd("library", { action: "list", query: q }) : renderLibrary(), 250);
});
$("#note-form").addEventListener("submit", (e) => {
  e.preventDefault(); const t = $("#note").value.trim(); if (!t) return;
  if (cmd("library", { action: "note", text: t })) { $("#note").value = ""; haptic(); }
});
function queueFiles(files) { S.uploads.push(...files); if (!S.uploading) nextUpload(); }
["#file", "#photo"].forEach((id) => $(id).addEventListener("change", (e) => { queueFiles([...e.target.files]); e.target.value = ""; }));
function flushUploads() { if (S.uploads.length && !S.uploading) nextUpload(); }
async function nextUpload() {
  const prog = $("#upload-progress");
  S.uploading = S.uploads.shift() || null;
  if (!S.uploading) { prog.hidden = true; return; }
  if (!S.authed) { S.uploads.unshift(S.uploading); S.uploading = null; return; }
  const f = S.uploading;
  if (f.size > 60 * 1024 * 1024) { toast(`${f.name} is too big (60 MB at most)`, "error"); return nextUpload(); }
  prog.hidden = false; $("span", prog).textContent = f.name;
  S.ws.send(JSON.stringify({ t: "upload", name: f.name, size: f.size, mime: f.type }));
  const CH = 512 * 1024;
  for (let off = 0; off < f.size; off += CH) {
    const buf = await f.slice(off, off + CH).arrayBuffer();
    while (S.ws.bufferedAmount > 2 * CH) await new Promise((r) => setTimeout(r, 40));
    S.ws.send(buf); $(".bar i", prog).style.width = `${Math.round(((off + buf.byteLength) / f.size) * 100)}%`;
  }
  S.ws.send(JSON.stringify({ t: "upload_end" }));
  $("span", prog).textContent = `${f.name}: reading it on the laptop…`;
}

// ── laptop: battery, power, Away mode ─────────────────────────────────
function sys(m) {
  S.sys = m.power || {}; if (m.away) S.away = m.away;
  const p = S.sys;
  if (p.battery != null) {
    $("#bat").textContent = `${p.battery}%`;
    $("#bat-sub").textContent = p.charging ? "Charging" : p.ac ? "Plugged in" : "On battery";
    const ring = $("#bat-ring"); ring.style.strokeDashoffset = 113.1 * (1 - p.battery / 100);
    ring.style.stroke = p.battery <= 20 ? "var(--red)" : p.battery <= 40 ? "var(--yellow)" : "var(--green)";
  } else { $("#bat").textContent = "AC"; $("#bat-sub").textContent = "No battery"; }
  $("#watts").textContent = p.watts ? `${p.watts} W` : p.ac ? "0 W" : "–";
  $("#watts-sub").textContent = S.away.on && S.away.energyWh ? `${S.away.energyWh} Wh while away` : p.watts ? "From battery" : p.ac ? "On mains power" : "Power draw";
  $("#profile").textContent = p.profile || "–";
  renderAway();
}
function renderAway() {
  const a = S.away || { on: false };
  document.body.classList.toggle("away", !!a.on);
  $("#away-switch").setAttribute("aria-checked", a.on ? "true" : "false");
  $("#away-card").classList.toggle("on", !!a.on);
  $("#away-dot").hidden = !a.on;
  const mins = a.on && a.since ? Math.max(0, Math.round((Date.now() - a.since) / 60000)) : 0;
  $("#away-sub").textContent = a.on
    ? `On for ${mins < 60 ? mins + " min" : Math.floor(mins / 60) + " h " + (mins % 60) + " min"}${a.agentsRunning ? ` · ${a.agentsRunning} agent${a.agentsRunning > 1 ? "s" : ""} working` : ""}${a.pausedAgents ? ` · ${a.pausedAgents} paused to save battery` : ""}`
    : `Low power. NEXUS and your agents keep running. Agents pause below ${a.minBattery || 20}% battery.`;
  const ul = $("#away-steps"); ul.replaceChildren();
  (a.on ? a.steps || [] : []).forEach((s) => ul.appendChild(el("li", "", s)));
  setStatus(STATE_TEXT[S.state] || S.state);
}
$("#away-switch").onclick = () => {
  const on = !(S.away && S.away.on);
  if (send({ t: "away", on })) { haptic(); toast(on ? "Away mode: the laptop goes quiet, I keep working" : "Welcome back. Everything's as you left it", "info"); }
};
document.querySelectorAll("#mode-seg button").forEach((b) => b.onclick = () => cmd("mode", { name: b.dataset.mode }));
$("#forget").onclick = () => {
  if (!confirm("Unpair this phone? You'll need a new code from the laptop to use it again.")) return;
  forgetPairing(); showPair(); if (S.ws) S.ws.close();
};

// ── tabs ──────────────────────────────────────────────────────────────
document.querySelectorAll("#tabs button").forEach((b) => b.onclick = () => {
  S.page = b.dataset.page; haptic();
  document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("on", x === b));
  document.querySelectorAll(".page").forEach((p) => p.hidden = p.id !== `page-${S.page}`);
  if (S.page === "laptop") send({ t: "status" });
  if (S.page === "chat") scrollDown(true);
});

// coming back to the app: refresh instead of waiting for the next status tick
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  if (!S.ws || S.ws.readyState > 1) { S.retry = 0; connect(); } else if (S.authed) send({ t: "status" });
});

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
// Ask iOS not to clear this app's storage when space runs low.
if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
// A pairing link (#pair=CODE) shows the pairing screen; otherwise log straight in.
if (new URLSearchParams(location.hash.slice(1)).get("pair") && !localStorage.getItem(TOKEN_KEY)) showPair(); else connect();
