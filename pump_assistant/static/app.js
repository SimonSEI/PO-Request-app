/**
 * Camera and mic sit behind FrameSource and AudioSource.
 * The browser uses getUserMedia. A later iOS app can implement the same two
 * interfaces with Meta Wearables (MWDATCamera stream and the glasses mic)
 * and send the same WebSocket messages. Nothing else in this file opens a camera.
 */

class FrameSource {
  async start() {}
  stop() {}
  /** Latest JPEG, already sized for upload, or null. */
  latest() { return null; }
}

class AudioSource {
  async start(_onPcm) {}
  stop() {}
}

class BrowserCameraFrameSource extends FrameSource {
  constructor(video) {
    super();
    this.video = video;
    this.stream = null;
    this.timer = null;
    this.frame = null;
    this.canvas = document.createElement("canvas");
  }

  async start(existing) {
    // One getUserMedia call can carry both camera and mic. iOS often allows
    // only one permission prompt per tap, so the page may hand in a shared stream.
    this.stream = existing || await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: false,
    });
    const videoTracks = this.stream.getVideoTracks();
    this.video.srcObject = videoTracks.length ? new MediaStream(videoTracks) : this.stream;
    await this.video.play();
    this.grab();
    this.timer = setInterval(() => this.grab(), 400);
  }

  grab() {
    const video = this.video;
    if (!video.videoWidth) return;
    const scale = Math.min(1280 / video.videoWidth, 720 / video.videoHeight, 1);
    const width = Math.max(16, Math.round(video.videoWidth * scale));
    const height = Math.max(16, Math.round(video.videoHeight * scale));
    this.canvas.width = width;
    this.canvas.height = height;
    const ctx = this.canvas.getContext("2d");
    ctx.drawImage(video, 0, 0, width, height);
    let quality = 0.7;
    let blob = null;
    let url = this.canvas.toDataURL("image/jpeg", quality);
    while (url.length > 140000 && quality > 0.35) {
      quality -= 0.1;
      url = this.canvas.toDataURL("image/jpeg", quality);
    }
    const bytes = atob(url.split(",")[1]);
    const out = new Uint8Array(bytes.length);
    for (let i = 0; i < bytes.length; i++) out[i] = bytes.charCodeAt(i);
    blob = out;
    this.frame = blob;
  }

  latest() { return this.frame; }

  stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    if (this.stream) this.stream.getVideoTracks().forEach((track) => track.stop());
    this.stream = null;
    this.frame = null;
  }
}

function resampleFloat(input, srcRate, dstRate) {
  if (srcRate === dstRate) return input;
  const step = srcRate / dstRate;
  const outLen = Math.max(1, Math.round(input.length * dstRate / srcRate));
  const out = new Float32Array(outLen);
  const last = input.length - 1;
  for (let i = 0; i < outLen; i++) {
    const pos = i * step;
    const j = Math.floor(pos);
    if (j >= last) out[i] = input[last];
    else {
      const frac = pos - j;
      out[i] = input[j] * (1 - frac) + input[j + 1] * frac;
    }
  }
  return out;
}

function floatTo16(input) {
  const out = new Int16Array(input.length);
  for (let i = 0; i < input.length; i++) {
    const s = Math.max(-1, Math.min(1, input[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

class BrowserMicAudioSource extends AudioSource {
  constructor(targetRate) {
    super();
    this.targetRate = targetRate;
    this.stream = null;
    this.ctx = null;
    this.node = null;
  }

  async start(onPcm, existing) {
    this.stream = existing || await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      video: false,
    });
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    this.ctx = new AudioCtx();
    if (this.ctx.state === "suspended") await this.ctx.resume();
    const source = this.ctx.createMediaStreamSource(this.stream);
    const node = this.ctx.createScriptProcessor(4096, 1, 1);
    node.onaudioprocess = (event) => {
      const input = event.inputBuffer.getChannelData(0);
      const resampled = resampleFloat(input, this.ctx.sampleRate, this.targetRate);
      onPcm(floatTo16(resampled), this.targetRate);
    };
    source.connect(node);
    // Do not connect to the speakers. That plays the mic back as an echo.
    const mute = this.ctx.createGain();
    mute.gain.value = 0;
    node.connect(mute);
    mute.connect(this.ctx.destination);
    this.node = node;
  }

  stop() {
    if (this.node) this.node.onaudioprocess = null;
    if (this.stream) this.stream.getAudioTracks().forEach((track) => track.stop());
    if (this.ctx) this.ctx.close();
    this.stream = null;
    this.node = null;
    this.ctx = null;
  }
}

const OUTBOX_KEY = "pa_outbox";
const TOKEN_KEY = "pa_token";

const loginForm = document.getElementById("login");
const callPane = document.getElementById("call");
const loginError = document.getElementById("login-error");
const statusEl = document.getElementById("status");
const lostEl = document.getElementById("lost");
const talkBtn = document.getElementById("talk");
const captions = document.getElementById("captions");
const confirmBox = document.getElementById("confirm");
const confirmText = document.getElementById("confirm-text");
const confirmTitle = document.getElementById("confirm-title");
const resultsEl = document.getElementById("results");
const loadedEl = document.getElementById("loaded");
const preview = document.getElementById("preview");

let ws = null;
let intentionalClose = false;
let announcedLoss = false;
let backoff = 500;
let conversationId = sessionStorage.getItem("pa_conversation") || "";
let watchTimer = null;
let watchIntervalMs = 3000;
let player = null;
let playAt = 0;
let playCtx = null;
let frameSource = null;
let audioSource = null;
let live = false;
let pendingKey = "";

function token() { return localStorage.getItem(TOKEN_KEY) || ""; }

function outbox() {
  try { return JSON.parse(localStorage.getItem(OUTBOX_KEY) || "[]"); }
  catch (_err) { return []; }
}
function saveOutbox(keys) { localStorage.setItem(OUTBOX_KEY, JSON.stringify(keys)); }
function enqueue(key) {
  const keys = outbox();
  if (!keys.includes(key)) keys.push(key);
  saveOutbox(keys);
}
function dequeue(key) { saveOutbox(outbox().filter((item) => item !== key)); }

function speak(text) {
  if (!window.speechSynthesis) return;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(new SpeechSynthesisUtterance(text));
}

function setStatus(text) { statusEl.textContent = text; }

function showLost() {
  lostEl.hidden = false;
  setStatus("Connection lost");
  if (!announcedLoss) {
    announcedLoss = true;
    speak("Connection lost. Reconnecting.");
  }
}

function hideLost() {
  lostEl.hidden = true;
  announcedLoss = false;
  backoff = 500;
}

function b64(bytes) {
  let bin = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

function pcmFromB64(value) {
  const bin = atob(value);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Int16Array(bytes.buffer);
}

function ensurePlayer() {
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!playCtx) playCtx = new AudioCtx();
  if (playCtx.state === "suspended") playCtx.resume();
  return playCtx;
}

function playPcm(int16, rate) {
  const ctx = ensurePlayer();
  const audio = new Float32Array(int16.length);
  for (let i = 0; i < int16.length; i++) audio[i] = int16[i] / 32768;
  const buffer = ctx.createBuffer(1, audio.length, rate);
  buffer.copyToChannel(audio, 0);
  const source = ctx.createBufferSource();
  source.buffer = buffer;
  source.connect(ctx.destination);
  const start = Math.max(ctx.currentTime + 0.05, playAt);
  source.start(start);
  playAt = start + buffer.duration;
}

function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
}

function sendFrame(bytes, purpose, requestId) {
  const sent = Date.now();
  send({
    type: "frame",
    purpose: purpose,
    request_id: requestId || "",
    jpeg_b64: b64(bytes),
    capture_ms: 0,
    client_sent_ms: sent,
  });
}

function connect() {
  if (!token()) return;
  intentionalClose = false;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(scheme + "://" + location.host + "/ws");
  ws.onopen = () => {
    const glasses = document.getElementById("glasses").checked;
    send({
      type: "hello",
      token: token(),
      conversation_id: conversationId,
      audio_rate: glasses ? 16000 : 24000,
      mic_profile: glasses ? "glasses" : "browser",
      replay_commits: outbox(),
      client_ms: Date.now(),
    });
    send({ type: "ping", client_ms: Date.now() });
  };
  ws.onmessage = (event) => handle(JSON.parse(event.data));
  ws.onclose = () => {
    ws = null;
    if (intentionalClose) return;
    showLost();
    setTimeout(connect, backoff);
    backoff = Math.min(backoff * 2, 5000);
  };
  ws.onerror = () => {};
}

function handle(msg) {
  if (msg.type === "error" && msg.code === "auth") {
    intentionalClose = true;
    if (ws) ws.close();
    localStorage.removeItem(TOKEN_KEY);
    callPane.hidden = true;
    loginForm.hidden = false;
    loginError.hidden = false;
    loginError.textContent = "That token is not on the list.";
    return;
  }
  if (msg.type === "ready") {
    hideLost();
    conversationId = msg.conversation_id || "";
    sessionStorage.setItem("pa_conversation", conversationId);
    if (msg.watch_interval_s) watchIntervalMs = msg.watch_interval_s * 1000;
    setStatus(live ? "Listening" : "Connected");
    send({ type: "pong", server_ms: msg.server_ms, client_ms: Date.now() });
    return;
  }
  if (msg.type === "ping") {
    send({ type: "pong", server_ms: msg.server_ms, client_ms: Date.now() });
    return;
  }
  if (msg.type === "connection_lost") {
    showLost();
    intentionalClose = false;
    if (ws) ws.close();
    return;
  }
  if (msg.type === "status") {
    const labels = { listening: "Listening", thinking: "Thinking", speaking: "Speaking", looking: "Looking now", watching: "Watching" };
    setStatus(labels[msg.status] || msg.status);
    return;
  }
  if (msg.type === "audio" && msg.pcm_b64) {
    playPcm(pcmFromB64(msg.pcm_b64), msg.rate || 24000);
    return;
  }
  if (msg.type === "caption") {
    captions.textContent += msg.text;
    return;
  }
  if (msg.type === "need_frame") {
    const frame = frameSource && frameSource.latest();
    if (frame) sendFrame(frame, "look", msg.request_id);
    return;
  }
  if (msg.type === "note_pending") {
    pendingKey = msg.idempotency_key;
    confirmTitle.textContent = msg.kind === "photo" ? "Keep this photo?" : "Save this note?";
    confirmText.textContent = msg.text;
    confirmBox.hidden = false;
    return;
  }
  if (msg.type === "note_result") {
    if (["committed", "already_committed", "cancelled", "not_found", "timeout"].includes(msg.status)) {
      dequeue(msg.idempotency_key);
    }
    if (msg.idempotency_key === pendingKey && msg.status !== "failed") confirmBox.hidden = true;
    if (msg.detail) captions.textContent += "\n" + msg.detail;
    return;
  }
  if (msg.type === "property_loaded") {
    loadedEl.textContent = "Loaded " + msg.title;
    return;
  }
  if (msg.type === "error") {
    captions.textContent += "\n" + (msg.error || "Error");
  }
}

function startWatch() {
  stopWatch();
  watchTimer = setInterval(() => {
    if (!document.getElementById("watch").checked) return;
    const frame = frameSource && frameSource.latest();
    if (frame) sendFrame(frame, "watch", "");
  }, watchIntervalMs);
}
function stopWatch() {
  if (watchTimer) clearInterval(watchTimer);
  watchTimer = null;
}

async function startCall() {
  const glasses = document.getElementById("glasses").checked;
  const rate = glasses ? 16000 : 24000;
  const stream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  frameSource = new BrowserCameraFrameSource(preview);
  audioSource = new BrowserMicAudioSource(rate);
  await frameSource.start(stream);
  await audioSource.start((pcm) => {
    const bytes = new Uint8Array(pcm.buffer);
    send({ type: "audio", pcm_b64: b64(bytes), rate: rate });
  }, stream);
  ensurePlayer();
  live = true;
  talkBtn.textContent = "End";
  talkBtn.classList.add("live");
  setStatus("Listening");
  if (document.getElementById("watch").checked) {
    send({ type: "watch", enabled: true });
    startWatch();
  }
}

function endCall() {
  live = false;
  stopWatch();
  if (audioSource) audioSource.stop();
  if (frameSource) frameSource.stop();
  audioSource = null;
  frameSource = null;
  talkBtn.textContent = "Talk";
  talkBtn.classList.remove("live");
  setStatus("Connected");
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const value = document.getElementById("token").value.trim();
  const response = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token: value }),
  });
  if (!response.ok) {
    loginError.hidden = false;
    loginError.textContent = "That token is not on the list.";
    return;
  }
  const body = await response.json();
  localStorage.setItem(TOKEN_KEY, value);
  loginForm.hidden = true;
  callPane.hidden = false;
  document.getElementById("who").textContent = body.name || "";
  connect();
});

if (token()) {
  loginForm.hidden = true;
  callPane.hidden = false;
  fetch("/api/me", { headers: { Authorization: "Bearer " + token() } })
    .then((response) => response.ok ? response.json() : Promise.reject())
    .then((body) => { document.getElementById("who").textContent = body.name || ""; })
    .catch(() => {});
  connect();
}

talkBtn.addEventListener("click", async () => {
  talkBtn.disabled = true;
  try {
    if (live) endCall();
    else await startCall();
  } catch (err) {
    setStatus("Camera or mic permission was blocked");
    captions.textContent = err && err.message ? err.message : "Permission blocked";
  } finally {
    talkBtn.disabled = false;
  }
});

document.getElementById("watch").addEventListener("change", (event) => {
  send({ type: "watch", enabled: event.target.checked });
  if (event.target.checked && live) startWatch();
  else stopWatch();
});

document.getElementById("search").addEventListener("click", async () => {
  const q = document.getElementById("property").value.trim();
  const response = await fetch("/api/properties?q=" + encodeURIComponent(q), {
    headers: { Authorization: "Bearer " + token() },
  });
  const data = await response.json();
  resultsEl.replaceChildren();
  (data.jobs || []).forEach((job) => {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = (job.client_name || job.title || "Job") + (job.site ? " — " + job.site : "") + " #" + job.id;
    button.addEventListener("click", () => send({
      type: "select_property",
      case_id: job.id,
      q: job.client_name || "",
      site: job.site || "",
    }));
    li.append(button);
    resultsEl.append(li);
  });
  (data.sites || []).forEach((site) => {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = site.title || site.path;
    button.addEventListener("click", () => send({ type: "select_property", q: site.title || q, site: site.title || q }));
    li.append(button);
    resultsEl.append(li);
  });
  if (data.error) captions.textContent = data.error;
});

document.getElementById("locate").addEventListener("click", () => {
  if (!navigator.geolocation) {
    loadedEl.textContent = "This browser has no location.";
    return;
  }
  navigator.geolocation.getCurrentPosition(async (pos) => {
    const response = await fetch("/api/locate", {
      method: "POST",
      headers: { Authorization: "Bearer " + token(), "Content-Type": "application/json" },
      body: JSON.stringify({ lat: pos.coords.latitude, lon: pos.coords.longitude }),
    });
    const data = await response.json();
    loadedEl.textContent = data.message || "Pick the property.";
  }, () => { loadedEl.textContent = "Location permission was blocked. Search for the property."; });
});

document.getElementById("confirm-yes").addEventListener("click", () => {
  if (!pendingKey) return;
  enqueue(pendingKey);
  send({ type: "confirm", idempotency_key: pendingKey });
  if (!ws || ws.readyState !== WebSocket.OPEN) showLost();
});
document.getElementById("confirm-no").addEventListener("click", () => {
  if (pendingKey) send({ type: "cancel", idempotency_key: pendingKey });
  confirmBox.hidden = true;
});

document.getElementById("typed").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = document.getElementById("typed-text");
  const text = input.value.trim();
  if (!text) return;
  captions.textContent += "\nYou: " + text + "\n";
  send({ type: "user_text", text: text });
  input.value = "";
});

// Field photos. Live preview is the video element. Only JPEG stills are uploaded.
// A near-duplicate interval frame is skipped on the phone (no model call).
const photoOpen = document.getElementById("photo-open");
const photoPane = document.getElementById("photos");
const photoPreview = document.getElementById("photo-preview");
const photoStatus = document.getElementById("photo-status");
const photoJobEl = document.getElementById("photo-job");
const whereEl = document.getElementById("where");
const placeAlts = document.getElementById("place-alts");
const threadEl = document.getElementById("thread");
const lookingEl = document.getElementById("looking");
let photoCfg = { photo_interval_s: 5, photo_review_recent: 8, photo_dup_threshold: 18 };
let photoStream = null;
let photoTimer = null;
let photoPoll = null;
let photoWatch = null;
let photoCase = null;
let photoConfirmed = false;
let lastFinger = null;
let lastFix = null;
let confirmFix = null;
let intervalIds = [];
let tapIds = [];
let spokenIds = new Set();
let heardThread = false;
let matchToken = 0;

function authHeaders(json) {
  const headers = { Authorization: "Bearer " + token() };
  if (json) headers["Content-Type"] = "application/json";
  return headers;
}

function haversineM(a, b) {
  const r = 6371000;
  const p1 = a.lat * Math.PI / 180, p2 = b.lat * Math.PI / 180;
  const dphi = (b.lat - a.lat) * Math.PI / 180;
  const dl = (b.lng - a.lng) * Math.PI / 180;
  const h = Math.sin(dphi / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return 2 * r * Math.asin(Math.min(1, Math.sqrt(h)));
}

function formatDistance(meters) {
  if (meters == null || Number.isNaN(meters)) return "";
  const feet = meters * 3.28084;
  if (feet < 1000) return Math.round(feet) + " ft";
  return (meters / 1609.344).toFixed(1) + " mi";
}

function gray16(video) {
  const canvas = document.createElement("canvas");
  canvas.width = 16;
  canvas.height = 16;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(video, 0, 0, 16, 16);
  const data = ctx.getImageData(0, 0, 16, 16).data;
  const out = new Uint8Array(256);
  for (let i = 0; i < 256; i++) {
    const o = i * 4;
    out[i] = (0.299 * data[o] + 0.587 * data[o + 1] + 0.114 * data[o + 2]) | 0;
  }
  return out;
}

function meanAbs(a, b) {
  if (!a || !b || a.length !== b.length) return 999;
  let sum = 0;
  for (let i = 0; i < a.length; i++) sum += Math.abs(a[i] - b[i]);
  return sum / a.length;
}

function captureStill() {
  const video = photoPreview;
  if (!video.videoWidth) return null;
  const maxEdge = 1600;
  const scale = Math.min(maxEdge / video.videoWidth, maxEdge / video.videoHeight, 1);
  const width = Math.max(16, Math.round(video.videoWidth * scale));
  const height = Math.max(16, Math.round(video.videoHeight * scale));
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  canvas.getContext("2d").drawImage(video, 0, 0, width, height);
  let quality = 0.82;
  let url = canvas.toDataURL("image/jpeg", quality);
  while (url.length > 500000 && quality > 0.5) {
    quality -= 0.08;
    url = canvas.toDataURL("image/jpeg", quality);
  }
  return { b64: url.split(",")[1], fingerprint: gray16(video) };
}

async function uploadStill(source, force) {
  if (!photoConfirmed || !photoCase) {
    photoStatus.textContent = "Confirm the pump before a photo is saved.";
    return null;
  }
  const shot = captureStill();
  if (!shot) {
    photoStatus.textContent = "Camera is not ready.";
    return null;
  }
  if (source === "interval" && !force && lastFinger && meanAbs(lastFinger, shot.fingerprint) < photoCfg.photo_dup_threshold) {
    photoStatus.textContent = "Unchanged — not uploaded.";
    return null;
  }
  const response = await fetch("/api/photos", {
    method: "POST",
    headers: authHeaders(true),
    body: JSON.stringify({
      case_id: photoCase.id,
      jpeg_base64: shot.b64,
      caption: source === "interval" ? "" : document.getElementById("caption").value.trim(),
      source: source,
      lat: lastFix ? lastFix.lat : null,
      lng: lastFix ? lastFix.lng : null,
    }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    photoStatus.textContent = data.error || "Photo was not saved.";
    return null;
  }
  if (data.skipped) {
    photoStatus.textContent = "Unchanged — not uploaded.";
    lastFinger = shot.fingerprint;
    return null;
  }
  lastFinger = shot.fingerprint;
  const id = data.photo_id || (data.photo && data.photo.id);
  if (id) {
    if (source === "interval") intervalIds.push(id);
    else tapIds.push(id);
  }
  photoStatus.textContent = source === "interval" ? "Saved a still." : "Photo saved.";
  return id;
}

function reviewPhotoIds() {
  const recent = intervalIds.slice(-photoCfg.photo_review_recent);
  const ids = [];
  recent.concat(tapIds).forEach((id) => { if (!ids.includes(id)) ids.push(id); });
  return ids;
}

async function sendReview(requestType, question) {
  if (!photoConfirmed || !photoCase) {
    photoStatus.textContent = "Confirm the pump first.";
    return;
  }
  const fresh = await uploadStill("tap", true);
  const ids = reviewPhotoIds();
  if (fresh && !ids.includes(fresh)) ids.push(fresh);
  const response = await fetch("/api/reviews", {
    method: "POST",
    headers: authHeaders(true),
    body: JSON.stringify({
      case_id: photoCase.id,
      request_type: requestType,
      question: question,
      photo_ids: ids,
    }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    photoStatus.textContent = data.error || "Could not reach Pump Manager.";
    return;
  }
  document.getElementById("caption").value = "";
  lookingEl.hidden = false;
  photoStatus.textContent = "Sent to Pump Manager.";
  pollThread();
}

function speakManager(text) {
  const mute = document.getElementById("speech-mute");
  if (!text || (mute && mute.checked) || !window.speechSynthesis) return;
  const utter = new SpeechSynthesisUtterance(text);
  utter.lang = "en-US";
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(utter);
}

function renderThread(thread) {
  const messages = (thread && thread.messages) || [];
  lookingEl.hidden = !(thread && thread.waiting);
  threadEl.replaceChildren();
  const firstPaint = !heardThread;
  messages.forEach((msg) => {
    const box = document.createElement("div");
    box.className = "msg " + (msg.role || "");
    const who = document.createElement("b");
    who.textContent = msg.role === "manager" ? "Pump Manager" : (msg.device_name || "You");
    box.append(who);
    const text = document.createElement("div");
    text.textContent = msg.text || "";
    box.append(text);
    (msg.steps || []).forEach((step) => {
      const line = document.createElement("label");
      line.className = "step-line";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = !!step.done;
      input.disabled = !!step.done;
      input.addEventListener("change", () => tickStep(msg.id, step.n));
      const span = document.createElement("span");
      span.textContent = step.n + ". " + step.text;
      line.append(input, span);
      box.append(line);
    });
    if (msg.role === "manager" && (msg.steps || []).length) {
      const done = document.createElement("button");
      done.type = "button";
      done.className = "secondary";
      done.textContent = "Done";
      done.addEventListener("click", () => sendReview("followup", "Done"));
      box.append(done);
    }
    threadEl.append(box);
    if (msg.role === "manager" && !firstPaint && !spokenIds.has(msg.id)) {
      spokenIds.add(msg.id);
      const steps = (msg.steps || []).map((step) => "Step " + step.n + ". " + step.text).join(" ");
      speakManager((msg.text || "") + (steps ? " " + steps : ""));
    } else if (msg.role === "manager") {
      spokenIds.add(msg.id);
    }
  });
  heardThread = true;
}

async function tickStep(messageId, n) {
  if (!photoCase) return;
  await fetch("/api/steps", {
    method: "POST",
    headers: authHeaders(true),
    body: JSON.stringify({ case_id: photoCase.id, message_id: messageId, done: [n] }),
  });
  pollThread();
}

async function pollThread() {
  if (!photoCase || !photoConfirmed) return;
  const response = await fetch("/api/thread?case_id=" + photoCase.id, { headers: authHeaders(false) });
  if (!response.ok) return;
  const data = await response.json();
  renderThread(data.thread || data);
}

function jobLabel(job) {
  return (job.client_name || job.pump_name || job.title || "Job") + (job.address || job.site ? " — " + (job.address || job.site) : "")
    + (job.distance_m != null ? " · " + formatDistance(job.distance_m) : "")
    + (job.id || job.case_id ? " #" + (job.case_id || job.id) : "");
}

async function confirmJob(job) {
  photoCase = {
    id: job.case_id || job.id,
    title: job.pump_name || job.title || "",
    client_name: job.client_name || "",
    address: job.address || job.site || "",
  };
  photoConfirmed = true;
  heardThread = false;
  spokenIds = new Set();
  intervalIds = [];
  tapIds = [];
  confirmFix = lastFix ? { lat: lastFix.lat, lng: lastFix.lng } : null;
  photoJobEl.textContent = "Photos go on " + jobLabel(photoCase);
  if (lastFix) {
    await fetch("/api/sites/confirm", {
      method: "POST",
      headers: authHeaders(true),
      body: JSON.stringify({
        case_id: photoCase.id,
        lat: lastFix.lat,
        lng: lastFix.lng,
        pump_name: photoCase.title,
        client_name: photoCase.client_name,
        address: photoCase.address,
      }),
    });
  }
  pollThread();
}

function showMatches(data) {
  placeAlts.replaceChildren();
  const job = data.job;
  const alts = data.alternatives || [];
  if (job) {
    whereEl.textContent = (data.matched ? "Best match" : "Nearest place") + (job.distance_m != null ? " · " + formatDistance(job.distance_m) : "");
    const best = document.createElement("button");
    best.type = "button";
    best.className = "best";
    best.textContent = "Confirm · " + jobLabel(job);
    best.addEventListener("click", () => confirmJob(job));
    placeAlts.append(best);
  } else {
    whereEl.textContent = data.message || "Search for the job.";
  }
  alts.forEach((alt) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = jobLabel(alt);
    if (alt.case_id) button.addEventListener("click", () => confirmJob(alt));
    else button.disabled = true;
    placeAlts.append(button);
  });
}

async function refreshMatch() {
  if (!lastFix || photoConfirmed) return;
  const tokenNow = ++matchToken;
  const response = await fetch("/api/locate", {
    method: "POST",
    headers: authHeaders(true),
    body: JSON.stringify({ lat: lastFix.lat, lng: lastFix.lng }),
  });
  if (tokenNow !== matchToken || photoConfirmed) return;
  const data = await response.json().catch(() => ({}));
  showMatches(data);
}

function onFix(pos) {
  const fix = { lat: pos.coords.latitude, lng: pos.coords.longitude };
  const moved = !lastFix || haversineM(lastFix, fix) > 30;
  lastFix = fix;
  if (photoConfirmed && confirmFix && haversineM(confirmFix, fix) > 150) {
    photoConfirmed = false;
    photoCase = null;
    photoJobEl.textContent = "You moved. Confirm the pump again.";
    confirmFix = null;
  }
  if (!photoConfirmed && moved) refreshMatch();
}

function startFix() {
  if (!navigator.geolocation || photoWatch != null) return;
  photoWatch = navigator.geolocation.watchPosition(onFix, () => {
    whereEl.textContent = "Location is off. Search for the job, then tap it.";
  }, { enableHighAccuracy: true, maximumAge: 10000, timeout: 20000 });
}

function stopFix() {
  if (photoWatch != null && navigator.geolocation) navigator.geolocation.clearWatch(photoWatch);
  photoWatch = null;
}

async function startPhotoCamera() {
  if (photoStream) return;
  photoStream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
    audio: false,
  });
  photoPreview.srcObject = photoStream;
  await photoPreview.play();
}

function stopPhotoCamera() {
  if (photoTimer) clearInterval(photoTimer);
  photoTimer = null;
  if (photoStream) photoStream.getTracks().forEach((track) => track.stop());
  photoStream = null;
  photoPreview.srcObject = null;
}

function startPhotoTimer() {
  if (photoTimer) clearInterval(photoTimer);
  const ms = Math.max(2000, (photoCfg.photo_interval_s || 5) * 1000);
  photoTimer = setInterval(() => {
    if (document.visibilityState !== "visible" || !photoConfirmed) return;
    uploadStill("interval", false).catch(() => {});
  }, ms);
}

photoOpen.addEventListener("click", async () => {
  const open = photoPane.hidden;
  photoPane.hidden = !open;
  photoOpen.textContent = open ? "Close photos" : "Photos";
  if (!open) {
    stopPhotoCamera();
    stopFix();
    if (photoPoll) clearInterval(photoPoll);
    photoPoll = null;
    return;
  }
  try {
    const cfg = await fetch("/api/config").then((r) => r.json());
    photoCfg = {
      photo_interval_s: cfg.photo_interval_s || 5,
      photo_review_recent: cfg.photo_review_recent || 8,
      photo_dup_threshold: cfg.photo_dup_threshold || 18,
    };
  } catch (_err) { /* defaults stand */ }
  try {
    await startPhotoCamera();
    photoStatus.textContent = "Live camera. A still is saved every " + photoCfg.photo_interval_s + " seconds when the picture changes.";
  } catch (err) {
    photoStatus.textContent = "Camera permission was blocked.";
  }
  startPhotoTimer();
  startFix();
  if (photoPoll) clearInterval(photoPoll);
  photoPoll = setInterval(() => { if (document.visibilityState === "visible") pollThread(); }, 4000);
});

document.addEventListener("visibilitychange", () => {
  if (photoPane.hidden) return;
  if (document.visibilityState === "hidden") stopFix();
  else startFix();
});

document.getElementById("snap").addEventListener("click", () => uploadStill("tap", true).catch((err) => {
  photoStatus.textContent = err && err.message ? err.message : "Photo was not saved.";
}));

document.getElementById("roll").addEventListener("change", async (event) => {
  const file = event.target.files && event.target.files[0];
  event.target.value = "";
  if (!file) return;
  if (file.type && file.type.startsWith("video/")) {
    photoStatus.textContent = "Video is not saved. Choose a photo.";
    return;
  }
  if (!photoConfirmed || !photoCase) {
    photoStatus.textContent = "Confirm the pump before a photo is saved.";
    return;
  }
  try {
    const bitmap = await createImageBitmap(file);
    const maxEdge = 1600;
    const scale = Math.min(maxEdge / bitmap.width, maxEdge / bitmap.height, 1);
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(16, Math.round(bitmap.width * scale));
    canvas.height = Math.max(16, Math.round(bitmap.height * scale));
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    const b64 = canvas.toDataURL("image/jpeg", 0.82).split(",")[1];
    const response = await fetch("/api/photos", {
      method: "POST",
      headers: authHeaders(true),
      body: JSON.stringify({
        case_id: photoCase.id,
        jpeg_base64: b64,
        caption: document.getElementById("caption").value.trim(),
        source: "upload",
        lat: lastFix ? lastFix.lat : null,
        lng: lastFix ? lastFix.lng : null,
      }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      photoStatus.textContent = data.error || "Photo was not saved.";
      return;
    }
    const id = data.photo_id || (data.photo && data.photo.id);
    if (id) tapIds.push(id);
    photoStatus.textContent = "Photo from the camera roll saved.";
  } catch (_err) {
    photoStatus.textContent = "That photo could not be read. Choose a JPEG.";
  }
});

document.getElementById("dictate").addEventListener("click", () => {
  const input = document.getElementById("caption");
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Rec) {
    input.focus();
    photoStatus.textContent = "Tap the microphone on the keyboard to dictate.";
    return;
  }
  const rec = new Rec();
  rec.lang = "en-US";
  rec.interimResults = false;
  rec.onresult = (ev) => {
    const said = ev.results[0][0].transcript;
    input.value = (input.value ? input.value + " " : "") + said;
  };
  rec.onerror = () => {
    input.focus();
    photoStatus.textContent = "Tap the microphone on the keyboard to dictate.";
  };
  try { rec.start(); }
  catch (_err) {
    input.focus();
    photoStatus.textContent = "Tap the microphone on the keyboard to dictate.";
  }
});

document.getElementById("ask").addEventListener("click", () => {
  const text = document.getElementById("caption").value.trim();
  if (!text) {
    photoStatus.textContent = "Type or speak the question first.";
    return;
  }
  const kind = (threadEl.querySelector(".msg")) ? "followup" : "ask";
  sendReview(kind, text);
});

document.getElementById("caption").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    document.getElementById("ask").click();
  }
});

document.getElementById("visit-done").addEventListener("click", () => {
  const text = document.getElementById("caption").value.trim();
  sendReview("visit_done", text || "Visit done");
});

document.getElementById("speech-mute").addEventListener("change", (event) => {
  localStorage.setItem("pa_speech_mute", event.target.checked ? "1" : "0");
  if (event.target.checked && window.speechSynthesis) window.speechSynthesis.cancel();
});
if (localStorage.getItem("pa_speech_mute") === "1") document.getElementById("speech-mute").checked = true;

document.getElementById("photo-search").addEventListener("click", async () => {
  const q = document.getElementById("photo-property").value.trim();
  const response = await fetch("/api/properties?q=" + encodeURIComponent(q), { headers: authHeaders(false) });
  const data = await response.json().catch(() => ({}));
  const list = document.getElementById("photo-results");
  list.replaceChildren();
  (data.jobs || []).forEach((job) => {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = jobLabel(job);
    button.addEventListener("click", () => confirmJob(job));
    li.append(button);
    list.append(li);
  });
  if (data.error) photoStatus.textContent = data.error;
});
