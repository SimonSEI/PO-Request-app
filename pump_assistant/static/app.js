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
const SVG_NS = "http://www.w3.org/2000/svg";

const $ = (id) => document.getElementById(id);
const loginScreen = $("login-screen");
const loginForm = $("login");
const loginSubmit = $("login-submit");
const callPane = $("call");
const loginError = $("login-error");
const statusEl = $("status");
const lostEl = $("lost");
const talkBtn = $("talk");
const talkLabel = $("talk-label");
const captions = $("captions");
const confirmWrap = $("confirm-wrap");
const confirmBox = $("confirm");
const confirmText = $("confirm-text");
const confirmTitle = $("confirm-title");
const confirmYes = $("confirm-yes");
const loadedEl = $("loaded");
const preview = $("preview");
const connEl = $("conn");
const connText = $("conn-text");
const offlineEl = $("offline");

let ws = null;
// XAI_VOICE_ENABLED on the server. Off: no voice socket at all, and the app opens to Photos.
let voiceEnabled = false;
const configReady = fetch("/api/config").then((r) => r.ok ? r.json() : {}).catch(() => ({}));
let intentionalClose = false;
let announcedLoss = false;
let backoff = 500;
let conversationId = sessionStorage.getItem("pa_conversation") || "";
let watchTimer = null;
let watchIntervalMs = 3000;
let player = null;
let playAt = 0;
let playCtx = null;
const playing = new Set();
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

// ---------- Small DOM helpers ----------

function icon(name, extra) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "ic" + (extra ? " " + extra : ""));
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG_NS, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

function setBusy(button, busy) {
  if (!button) return;
  button.classList.toggle("is-busy", !!busy);
  button.disabled = !!busy;
}

// ---------- Trace: what the mic and voice did, sent to the server log so a lost question can be found ----------
const traceStart = Date.now();
let traceQueue = [];
let traceTimer = null;
function trace(event, detail) {
  traceQueue.push({ t: ((Date.now() - traceStart) / 1000).toFixed(1), e: event, d: detail == null ? "" : String(detail).slice(0, 200) });
  if (traceQueue.length > 60) traceQueue = traceQueue.slice(-60);
  if (!traceTimer) traceTimer = setTimeout(flushTrace, 3000);
}
function flushTrace(leaving) {
  clearTimeout(traceTimer);
  traceTimer = null;
  if (!traceQueue.length || !token()) return;
  let caseId = 0;
  try { caseId = photoCase ? photoCase.id : 0; } catch (_err) { /* not set up yet */ }
  const body = JSON.stringify({ events: traceQueue.splice(0, 40), case_id: caseId || 0 });
  if (leaving && navigator.sendBeacon) { navigator.sendBeacon("/api/client-log", new Blob([body], { type: "application/json" })); return; }
  fetch("/api/client-log", { method: "POST", headers: authHeaders(true), body: body, keepalive: true }).catch(() => {});
}
window.addEventListener("pagehide", () => flushTrace(true));
document.addEventListener("visibilitychange", () => { trace(document.hidden ? "page-hidden" : "page-visible"); if (document.hidden) flushTrace(true); });

// ---------- Read-aloud voice ----------
// Every answer is read by one natural voice, Andrew, made on the server (/api/speech). If that fails,
// the phone's best installed voice reads it instead, so a reply is never silent.
const ROBOTIC = /^(Albert|Bad News|Bahh|Bells|Boing|Bubbles|Cellos|Good News|Jester|Organ|Superstar|Trinoids|Whisper|Wobble|Zarvox|Fred|Junior|Ralph|Kathy|Grandma|Grandpa|Eddy|Flo|Reed|Rocko|Sandy|Shelley)\b/i;
const SILENT_CLIP = "data:audio/wav;base64,UklGRkQDAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YSADAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgA==";
let voices = [];
let tts = { enabled: false, default: "" };
const ttsAudio = new Audio();
ttsAudio.setAttribute("playsinline", "");
["ended", "pause"].forEach((type) => ttsAudio.addEventListener(type, () => setTimeout(() => {
  if (typeof reviveCamera === "function") reviveCamera();
}, 300)));
let sayTurn = 0;
localStorage.removeItem("pa_voice");  // the old voice picker's choice

function voiceScore(v) {
  if (!/^en/i.test(v.lang) || ROBOTIC.test(v.name)) return -1;
  let score = 0;
  if (/premium/i.test(v.name)) score += 6;
  if (/enhanced|neural|natural/i.test(v.name)) score += 4;
  if (/^Google US English/i.test(v.name)) score += 3;
  if (/^en[-_]US/i.test(v.lang)) score += 0.5;
  if (v.localService) score += 0.25;  // works without signal
  return score;
}

/** Andrew, when the server voice is on. */
function naturalChoice() {
  return tts.enabled && tts.default ? tts.default : null;
}

/** The fallback: the phone's best installed voice. */
function chosenVoice() {
  return voices.slice().sort((a, b) => voiceScore(b) - voiceScore(a))[0] || null;
}

function loadVoices() {
  voices = window.speechSynthesis ? window.speechSynthesis.getVoices().filter((v) => voiceScore(v) >= 0) : [];
}

function stopSpeech() {
  sayTurn += 1;
  try { ttsAudio.pause(); } catch (_err) { /* nothing playing */ }
  if (window.speechSynthesis) window.speechSynthesis.cancel();
  // Cut off (the tech tapped the mic, or a newer answer): the mic may listen again at once.
  clearTimeout(speakTail);
  if (speaking) { speaking = false; micTracks(true); }
}

/** While Pump Manager's voice plays the mic stays off (Dec 2026: with AirPods in, an open mic drops them into
 *  call-quality audio - the raspy voice). Long answers play in parts, and in the gap between two parts the mic
 *  could start listening again; `speaking` holds it off from the first word until 300 ms after the last, so the
 *  reply's own echo isn't heard either. Tapping the mic still interrupts (stopSpeech) and listens at once. */
let speaking = false;
let speakTail = null;
const SPEAK_TAIL_MS = 300;
function micTracks(on) {
  const src = typeof audioSource !== "undefined" ? audioSource : null;
  const stream = src && src.stream;
  if (stream) stream.getAudioTracks().forEach((track) => { track.enabled = on; });
  const ctx = src && src.ctx;
  if (ctx) { try { if (on) ctx.resume(); else ctx.suspend(); } catch (_err) { /* closed */ } }
}
function speakingStart() {
  clearTimeout(speakTail);
  if (!speaking) trace("mic-off-for-voice");
  speaking = true;
  micTracks(false);
}
function speakingEnd(then) {
  clearTimeout(speakTail);
  speakTail = setTimeout(() => {
    speaking = false;
    micTracks(true);
    trace("mic-back-after-voice");
    if (then) then();
  }, SPEAK_TAIL_MS);
}

/** iPhone keeps audio in "call" mode (built-in mic + loudspeaker) after the mic has listened, so answers came
 *  out of the speaker even with AirPods in. Switch to plain playback (follows AirPods/Bluetooth) while talking,
 *  and back to automatic before listening. Safari 16.4+; elsewhere nothing happens. */
function audioMode(type) {
  try {
    const session = navigator.audioSession;
    if (session && session.type !== type) {
      session.type = type;
      trace("audio-mode", type);
    }
  } catch (_err) { /* not supported */ }
}

/** Photo numbers are database ids, meaningless out loud (the server's voice drops them the same way). */
function unnumberPhotos(text) {
  const num = "(?:#|no\\.?\\s*|number\\s+|id\\s+)?\\d+";
  return String(text)
    .replace(new RegExp("\\s*\\((?:see\\s+)?(?:photo|picture|image|still)s?\\s*" + num + "[^)]*\\)", "gi"), "")
    .replace(new RegExp("\\b(photo|picture|image|still)s\\s*" + num + "(?:\\s*(?:to|through|-|–|and|,|&)\\s*" + num + ")+", "gi"),
      (_m, w) => "the latest " + w.toLowerCase() + "s")
    .replace(new RegExp("\\b(photo|picture|image|still)\\s*" + num + "\\b", "gi"), (_m, w) => "one " + w.toLowerCase())
    .replace(/\b(these|those|the|all)\s+\d+\s+(photos|pictures|images|stills)\b/gi, "$1 $2")
    .replace(/(^|[.!?]\s+)(the latest|one) /g, (_m, a, b) => a + b[0].toUpperCase() + b.slice(1) + " ");
}

/** The phone's own voice, in sentence-sized pieces so it pauses like a person. onDone runs when it ends. */
function phoneSay(text, onDone) {
  if (!window.speechSynthesis) { if (onDone) onDone(); return; }
  audioMode("playback");
  text = unnumberPhotos(text);
  const turn = sayTurn;
  const voice = chosenVoice();
  const parts = String(text).replace(/\s+/g, " ").match(/[^.!?]+[.!?]*\s*/g) || [text];
  let last = null;
  parts.forEach((part) => {
    const piece = part.trim();
    if (!piece) return;
    const utter = new SpeechSynthesisUtterance(piece);
    if (voice) utter.voice = voice;
    utter.lang = voice ? voice.lang : "en-US";
    utter.rate = 1;
    utter.pitch = 1;
    last = utter;
    window.speechSynthesis.speak(utter);
  });
  if (!last) { if (onDone) onDone(); return; }
  if (onDone) {
    last.onend = () => { if (turn === sayTurn) onDone(); };
    last.onerror = last.onend;
  }
}

/** Read text aloud: the natural voice if it's on and answers, otherwise the phone's voice.
 *  onDone runs once it has finished (not if something newer interrupts it). */
const CLIP_START_MS = 20000;  // longer than the server takes to try every voice
const CLIP_STALL_MS = 6000;
/** Play one clip on the shared (tap-unlocked) player. Resolves when it ends; rejects if it can't play. */
function playUrl(url) {
  return new Promise((resolve, reject) => {
    if (ttsAudio.src.startsWith("blob:")) URL.revokeObjectURL(ttsAudio.src);
    const turn = sayTurn;
    let at = 0;
    let moved = Date.now();
    // A clip that never starts, or stops partway, may fire no event at all. The mic is off until the voice is done,
    // so without this the tech would hear nothing and not be heard either.
    const guard = setInterval(() => {
      if (turn !== sayTurn) { clearInterval(guard); return; }  // something newer is playing
      if (ttsAudio.currentTime !== at) { at = ttsAudio.currentTime; moved = Date.now(); return; }
      if (Date.now() - moved < (at ? CLIP_STALL_MS : CLIP_START_MS)) return;
      fail(new Error("audio stalled"));
      try { ttsAudio.pause(); } catch (_err) { /* nothing playing */ }
    }, 500);
    const fail = (err) => { clearInterval(guard); reject(err); };
    ttsAudio.onended = () => { clearInterval(guard); resolve(); };
    ttsAudio.onerror = () => fail(new Error("audio error"));
    ttsAudio.src = url;
    const played = ttsAudio.play();
    if (played && played.catch) played.catch(fail);
  });
}

/** Read text aloud in Andrew's voice. The server streams it, so he starts in about a second whatever the
 *  length; if that fails, the phone's voice reads it. onDone runs once it has finished (not if interrupted). */
async function say(text, onDone) {
  if (!text) return;
  stopListening();
  stopSpeech();
  audioMode("playback");
  const turn = sayTurn;
  speakingStart();
  // Done (not cut off): the mic comes back after the tail, then whatever was waiting (listening again).
  const finish = () => { if (turn === sayTurn) speakingEnd(onDone); };
  const natural = naturalChoice();
  if (!natural || !token()) { phoneSay(text, finish); return; }
  const words = String(text).replace(/\s+/g, " ").trim().slice(0, 4000);
  const clipUrl = (part) => "/api/speech/stream?voice=" + encodeURIComponent(natural) + "&text=" + encodeURIComponent(part);
  trace("say", words.slice(0, 60));
  const parts = speechParts(words);
  if (parts.length > 1) { await sayParts(parts, clipUrl, turn, finish); return; }
  try {
    await playUrl(clipUrl(words));
  } catch (err) {
    // Cut off by something newer (another answer, the tech talking) is not a failure.
    if (turn !== sayTurn) { trace("say-interrupted"); return; }
    trace("say-failed", (err && err.message) || "play refused");
    phoneSay(words, finish);
    return;
  }
  trace("said");
  finish();
}

/** A long answer (Pump Manager's steps, a briefing) in pieces: a short first sentence, so the voice starts in about
 *  a second instead of after the whole answer is made (5-7 s for 900 characters), then about 250 characters each. */
function speechParts(text) {
  if (text.length <= 300) return [text];
  const sentences = text.match(/[^.!?]+(?:[.!?]+["')\]]*|$)\s*/g) || [text];
  const parts = [];
  let current = "";
  sentences.forEach((raw) => {
    const sentence = raw.trim();
    if (!sentence) return;
    const limit = parts.length ? 260 : 140;  // the first piece short: it's the one the tech waits for
    if (current && (current + " " + sentence).length > limit) { parts.push(current); current = sentence; }
    else current = current ? current + " " + sentence : sentence;
  });
  if (current) parts.push(current);
  return parts;
}

async function sayParts(parts, clipUrl, turn, onDone) {
  audioMode("playback");  // stay in playback across the gap between parts (AirPods stay out of call mode)
  speakingStart();
  const fetchClip = (part) => fetch(clipUrl(part), { headers: authHeaders(false) }).then((r) => {
    if (!r.ok) throw new Error("voice " + r.status);
    return r.blob();
  });
  let next = fetchClip(parts[0]);
  for (let i = 0; i < parts.length; i += 1) {
    let clip;
    try {
      clip = await next;
      if (turn !== sayTurn) return;
      next = i + 1 < parts.length ? fetchClip(parts[i + 1]) : null;  // made while this one plays
      if (next) next.catch(() => {});
      audioMode("playback");
      await playUrl(URL.createObjectURL(clip));
    } catch (err) {
      if (turn !== sayTurn) { trace("say-interrupted"); return; }
      trace("say-failed", (err && err.message) || "play refused");
      phoneSay(parts.slice(i).join(" "), onDone);
      return;
    }
    if (turn !== sayTurn) return;
  }
  trace("said", parts.length + " parts");
  if (turn === sayTurn && onDone) onDone();
}

configReady.then((cfg) => {
  if (cfg && cfg.tts && cfg.tts.enabled) tts = cfg.tts;
  const named = cfg && cfg.tts && cfg.tts.voices && cfg.tts.voices[0];
  if (named && named.name) document.querySelectorAll(".voice-name").forEach((node) => { node.textContent = named.name; });
});
if (window.speechSynthesis) {
  loadVoices();
  window.speechSynthesis.addEventListener("voiceschanged", loadVoices);
}
document.getElementById("voice-test").addEventListener("click", () => {
  primeSpeech();
  say("Pump Manager here. Check the intake screen for debris, then reset the drive once and watch the amps.");
});

function speak(text) {
  say(text);
}

// ---------- Connection and status ----------

function setStatus(text, kind) {
  statusEl.textContent = text;
  statusEl.classList.toggle("is-error", kind === "error");
  statusEl.classList.toggle("is-live", kind === "live");
}

function setConn(state) {
  const labels = { wait: "Connecting", ok: "Online", lost: "Reconnecting", offline: "Offline", down: "Voice down" };
  connText.textContent = labels[state] || state;
  connEl.className = "pill " + (state === "ok" ? "pill-ok" : state === "wait" ? "pill-wait" : "pill-bad");
}

let voiceDown = "";

function showVoiceDown(reason) {
  const first = voiceDown !== reason;
  voiceDown = reason;
  lostEl.hidden = true;
  setConn("down");
  setStatus(reason, "error");
  if (first) {
    addCaption("\n" + reason);
    speak(reason);
  }
  if (loadedEl.querySelector(".spinner")) loadedEl.replaceChildren(icon("alert"), document.createTextNode("Can't load: " + reason));
}

function showLost() {
  if (!voiceEnabled) return;
  lostEl.hidden = false;
  setConn(navigator.onLine === false ? "offline" : "lost");
  setStatus("Connection lost", "error");
  if (!announcedLoss) {
    announcedLoss = true;
    speak("Connection lost. Reconnecting.");
  }
}

function hideLost() {
  lostEl.hidden = true;
  announcedLoss = false;
  backoff = 500;
  setConn("ok");
}

function updateOnline() {
  offlineEl.hidden = navigator.onLine !== false;
  document.body.classList.toggle("is-offline", navigator.onLine === false);
  if (navigator.onLine === false) setConn("offline");
  else if (ws && ws.readyState === WebSocket.OPEN && lostEl.hidden) setConn("ok");
}
window.addEventListener("online", updateOnline);
window.addEventListener("offline", updateOnline);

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
  playing.add(source);
  source.onended = () => playing.delete(source);
}

/** Barge-in: drop everything already queued so the tech can talk over the assistant. */
function stopPlayback() {
  playing.forEach((source) => { try { source.stop(); } catch (_err) { /* already ended */ } });
  playing.clear();
  playAt = 0;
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
  if (!token() || !voiceEnabled) return;
  intentionalClose = false;
  if (lostEl.hidden) setConn("wait");
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(scheme + "://" + location.host + "/ws");
  ws.onopen = () => {
    const glasses = $("glasses").checked;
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
    if (voiceDown) {
      // xAI refused for a reason a quick retry won't fix (no credit, bad key): say it once, retry slowly.
      setConn("down");
      setTimeout(connect, 60000);
      return;
    }
    showLost();
    setTimeout(connect, backoff);
    backoff = Math.min(backoff * 2, 5000);
  };
  ws.onerror = () => {};
}

function addCaption(text) {
  captions.textContent += text;
  captions.scrollTop = captions.scrollHeight;
}

function showConfirm() {
  confirmWrap.hidden = false;
  confirmBox.hidden = false;
  setBusy(confirmYes, false);
}
function hideConfirm() {
  confirmBox.hidden = true;
  confirmWrap.hidden = true;
  setBusy(confirmYes, false);
}

function showLogin(message) {
  callPane.hidden = true;
  loginScreen.hidden = false;
  if (message) {
    loginError.hidden = false;
    loginError.textContent = message;
  }
}

function showApp(name) {
  loginScreen.hidden = true;
  callPane.hidden = false;
  $("who").textContent = name || "";
}

function handle(msg) {
  if (msg.type === "error" && msg.code === "voice_off") {
    // The server has voice off: stop, and never retry or show a banner.
    intentionalClose = true;
    voiceEnabled = false;
    applyVoiceMode();
    if (ws) ws.close();
    return;
  }
  if (msg.type === "error" && msg.code === "auth") {
    intentionalClose = true;
    if (ws) ws.close();
    localStorage.removeItem(TOKEN_KEY);
    showLogin("That token is not on the list.");
    return;
  }
  if (msg.type === "ready") {
    voiceDown = "";
    hideLost();
    conversationId = msg.conversation_id || "";
    sessionStorage.setItem("pa_conversation", conversationId);
    if (msg.watch_interval_s) watchIntervalMs = msg.watch_interval_s * 1000;
    setStatus(live ? "Listening" : "Connected", live ? "live" : "");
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
    setStatus(labels[msg.status] || msg.status, live ? "live" : "");
    return;
  }
  if (msg.type === "interrupt") {
    stopPlayback();
    return;
  }
  if (msg.type === "audio" && msg.pcm_b64) {
    playPcm(pcmFromB64(msg.pcm_b64), msg.rate || 24000);
    return;
  }
  if (msg.type === "caption") {
    addCaption(msg.text);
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
    showConfirm();
    return;
  }
  if (msg.type === "note_result") {
    if (["committed", "already_committed", "cancelled", "not_found", "timeout"].includes(msg.status)) {
      dequeue(msg.idempotency_key);
    }
    if (msg.idempotency_key === pendingKey && msg.status !== "failed") hideConfirm();
    else if (msg.idempotency_key === pendingKey) setBusy(confirmYes, false);
    if (msg.detail) addCaption("\n" + msg.detail);
    return;
  }
  if (msg.type === "property_loaded") {
    loadedEl.replaceChildren(icon("check"), document.createTextNode("Loaded " + msg.title));
    return;
  }
  if (msg.type === "error" && msg.code === "voice" && msg.fatal) {
    showVoiceDown(msg.error || "Voice is not available.");
    return;
  }
  if (msg.type === "error") {
    if (msg.code === "vision") setStatus("Camera can't be read", "error");
    addCaption("\n" + (msg.error || "Error"));
  }
}

function startWatch() {
  stopWatch();
  watchTimer = setInterval(() => {
    if (!$("watch").checked) return;
    const frame = frameSource && frameSource.latest();
    if (frame) sendFrame(frame, "watch", "");
  }, watchIntervalMs);
}
function stopWatch() {
  if (watchTimer) clearInterval(watchTimer);
  watchTimer = null;
}

function setTalkButton(isLive) {
  talkLabel.textContent = isLive ? "End" : "Talk";
  talkBtn.setAttribute("aria-label", isLive ? "End" : "Talk");
  talkBtn.classList.toggle("live", isLive);
  talkBtn.querySelector("use").setAttribute("href", isLive ? "#i-stop" : "#i-mic");
  preview.parentElement.classList.toggle("is-live", isLive);
}

async function startCall() {
  const glasses = $("glasses").checked;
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
  setTalkButton(true);
  setStatus("Listening", "live");
  if ($("watch").checked) {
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
  setTalkButton(false);
  setStatus("Connected");
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const value = $("token").value.trim();
  loginError.hidden = true;
  if (!value) {
    loginError.hidden = false;
    loginError.textContent = "Paste the device token first.";
    return;
  }
  setBusy(loginSubmit, true);
  let response = null;
  try {
    response = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: value }),
    });
  } catch (_err) {
    setBusy(loginSubmit, false);
    loginError.hidden = false;
    loginError.textContent = "No connection. Try again when you have signal.";
    return;
  }
  setBusy(loginSubmit, false);
  if (!response.ok) {
    loginError.hidden = false;
    loginError.textContent = "That token is not on the list.";
    return;
  }
  const body = await response.json();
  localStorage.setItem(TOKEN_KEY, value);
  showApp(body.name || "");
  startApp();
});

function applyVoiceMode() {
  document.body.classList.toggle("voice-off", !voiceEnabled);
  $("tab-talk-label").textContent = voiceEnabled ? "Talk" : "Property";
  $("tab-talk").querySelector("use").setAttribute("href", voiceEnabled ? "#i-mic" : "#i-search");
  if (!voiceEnabled) {
    lostEl.hidden = true;
    if (live) endCall();
  }
}

/** After sign-in: voice on opens the call socket; voice off goes straight to Photos and never calls xAI. */
async function startApp() {
  const cfg = await configReady;
  voiceEnabled = !!cfg.voice_enabled;
  applyVoiceMode();
  if (voiceEnabled) connect();
  else if (photoPane.hidden) openPhotos();
}

if (token()) {
  showApp("");
  fetch("/api/me", { headers: { Authorization: "Bearer " + token() } })
    .then((response) => response.ok ? response.json() : Promise.reject())
    .then((body) => { $("who").textContent = body.name || ""; })
    .catch(() => {});
  // Wait until the photo code below has loaded.
  setTimeout(startApp, 0);
}
updateOnline();

talkBtn.addEventListener("click", async () => {
  talkBtn.disabled = true;
  try {
    if (live) endCall();
    else {
      setStatus("Starting camera and mic");
      await startCall();
    }
  } catch (err) {
    setStatus("Camera or mic permission was blocked", "error");
    captions.textContent = err && err.message ? err.message : "Permission blocked";
  } finally {
    talkBtn.disabled = false;
  }
});

$("watch").addEventListener("change", (event) => {
  send({ type: "watch", enabled: event.target.checked });
  if (event.target.checked && live) startWatch();
  else stopWatch();
});

function pickButton(title, sub, meta, onClick) {
  const button = el("button", "pick");
  button.type = "button";
  const text = el("span", "pick-text");
  text.append(el("span", "pick-title", title));
  if (sub) text.append(el("span", "pick-sub", sub));
  button.append(text);
  if (meta) button.append(el("span", "pick-meta", meta));
  button.append(icon("chevron-right", "pick-chev"));
  if (onClick) button.addEventListener("click", onClick);
  else button.disabled = true;
  return button;
}

function stateRow(text, kind) {
  const row = el("li", "search-state" + (kind === "error" ? " is-error" : ""));
  if (kind === "loading") row.append(el("span", "spinner"));
  else if (kind === "error") row.append(icon("alert"));
  row.append(document.createTextNode(text));
  return row;
}

// One search for the whole app: the Find the job sheet (type-ahead, never pins).
$("find-job").addEventListener("click", () => {
  if (photoPane.hidden) openPhotos().catch(() => {});
  openPlaceSheet();
});

confirmYes.addEventListener("click", () => {
  if (!pendingKey) return;
  enqueue(pendingKey);
  send({ type: "confirm", idempotency_key: pendingKey });
  setBusy(confirmYes, true);
  if (!ws || ws.readyState !== WebSocket.OPEN) showLost();
});
$("confirm-no").addEventListener("click", () => {
  if (pendingKey) send({ type: "cancel", idempotency_key: pendingKey });
  hideConfirm();
});

$("typed").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("typed-text");
  const text = input.value.trim();
  if (!text) return;
  addCaption("\nYou: " + text + "\n");
  send({ type: "user_text", text: text });
  input.value = "";
});

// ---------- Field photos ----------
// Live preview is the video element. Only JPEG stills are uploaded.
// A near-duplicate interval frame is skipped on the phone (no model call).
const photoOpen = $("photo-open");
const photoPane = $("photos");
const photoPreview = $("photo-preview");
const photoStatus = $("photo-status");
const photoJobEl = $("photo-job");
const jobPill = $("job-pill");
const whereEl = $("where");
const placeAlts = $("place-alts");
const placeSheet = $("place-sheet");
const threadEl = $("thread");
const threadSheet = $("thread-sheet");
const threadBadge = $("thread-badge");
const composer = $("composer");
const lookingEl = $("looking");
const camBlocked = $("cam-blocked");
const photoResults = $("photo-results");
let photoCfg = { photo_interval_s: 5, photo_review_recent: 3, photo_dup_threshold: 18 };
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
let unmatched = [];  // answers read out as soon as they came back, until the thread shows them with an id
let polled = new Set();  // answers the thread poll read out while their question was still being answered
let askCount = 0;
let seenIds = new Set();
let heardThread = false;
let matchToken = 0;
let statusTimer = null;
// Waiting on Pump Manager: when the question went out, and why it won't be answered if the hand-off failed.
const REVIEW_PATIENCE_MS = 10 * 60 * 1000;  // Pump Manager may dig through manuals and history
let reviewSentAt = 0;
let threadWaiting = false;
let reviewProblem = "";

function authHeaders(json) {
  const headers = { Authorization: "Bearer " + token() };
  if (json) headers["Content-Type"] = "application/json";
  return headers;
}

/** Camera toast. kind: "", "ok" or "error". Short messages fade after a few seconds. */
function setPhotoStatus(text, kind, sticky) {
  photoStatus.textContent = text || "";
  photoStatus.classList.toggle("is-ok", kind === "ok");
  photoStatus.classList.toggle("is-error", kind === "error");
  if (statusTimer) clearTimeout(statusTimer);
  statusTimer = null;
  if (text && !sticky) {
    statusTimer = setTimeout(() => { photoStatus.textContent = ""; }, kind === "error" ? 6000 : 3500);
  }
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
    setPhotoStatus("Confirm the pump before a photo is saved.", "error");
    if (source !== "interval") openPlaceSheet();
    return null;
  }
  const shot = captureStill();
  if (!shot) {
    setPhotoStatus("Camera is not ready.", "error");
    return null;
  }
  if (source === "interval" && !force && lastFinger && meanAbs(lastFinger, shot.fingerprint) < photoCfg.photo_dup_threshold) {
    setPhotoStatus("Unchanged — not uploaded.");
    return null;
  }
  const response = await fetch("/api/photos", {
    method: "POST",
    headers: authHeaders(true),
    body: JSON.stringify({
      case_id: photoCase.id,
      jpeg_base64: shot.b64,
      caption: source === "interval" ? "" : $("caption").value.trim(),
      source: source,
      lat: lastFix ? lastFix.lat : null,
      lng: lastFix ? lastFix.lng : null,
    }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    setPhotoStatus(data.error || "Photo was not saved.", "error");
    return null;
  }
  if (data.skipped) {
    setPhotoStatus("Unchanged — not uploaded.");
    lastFinger = shot.fingerprint;
    return null;
  }
  lastFinger = shot.fingerprint;
  const id = data.photo_id || (data.photo && data.photo.id);
  if (id) {
    if (source === "interval") intervalIds.push(id);
    else tapIds.push(id);
  }
  setPhotoStatus(source === "interval" ? "Saved a still." : "Photo saved.", "ok");
  return id;
}

function reviewPhotoIds() {
  const recent = intervalIds.slice(-photoCfg.photo_review_recent);
  const ids = [];
  recent.concat(tapIds).forEach((id) => { if (!ids.includes(id)) ids.push(id); });
  return ids;
}

// The moment the tech starts talking or typing, the Mac starts reading the job and the newest photo, so when the
// question arrives it only has the question's own words left to read (~5 s sooner). The question then goes with
// those same photos, or the Mac would have to read a new one from scratch.
let primed = null;  // { caseId, ids, at }
let priming = null;  // the head start in flight; a question waits only a few hundred ms, then goes ahead
let lastMicEndAt = 0;  // when the mic decided the tech had finished, for the send-hop timing
function primeAnswer() {
  if (!photoConfirmed || !photoCase || priming || asking) return priming;
  if (primed && primed.caseId === photoCase.id && Date.now() - primed.at < 40000) return null;
  priming = primeNow().finally(() => { priming = null; });
  return priming;
}
async function primeNow() {
  const caseId = photoCase.id;
  const before = askCount;
  try {
    const fresh = await uploadStill("tap", true).catch(() => null);
    if (!photoCase || photoCase.id !== caseId) return;
    const ids = reviewPhotoIds();
    if (fresh && !ids.includes(fresh)) ids.push(fresh);
    const response = await fetch("/api/reviews/prime", {
      method: "POST", headers: authHeaders(true), body: JSON.stringify({ case_id: caseId, photo_ids: ids }),
    });
    // Finished after its question went without it: the next question starts from the photos of its own moment.
    if (response.ok && photoCase && photoCase.id === caseId && before === askCount) primed = { caseId: caseId, ids: ids, at: Date.now() };
    trace("primed", response.status + " photos " + ids.slice(-1));
  } catch (_err) { /* no head start this time; the question still works */ }
}

async function sendReview(requestType, question) {
  trace("send", requestType + ": " + question);
  if (!photoConfirmed || !photoCase) {
    trace("send-blocked", "no job confirmed");
    setPhotoStatus("Confirm the pump first.", "error");
    openPlaceSheet();
    return;
  }
  const askBtn = $("ask");
  setBusy(askBtn, true);
  asking = true;
  polled = new Set();
  const micEndAt = lastMicEndAt;
  lastMicEndAt = 0;  // for this question only: a typed one later has no mic time
  stopListening();
  if (document.activeElement === $("caption")) $("caption").blur();  // keyboard down; the mic comes back after
  showMic();
  try {
    if (priming) await Promise.race([priming, new Promise((done) => setTimeout(done, 300))]);
    let ids;
    if (primed && primed.caseId === photoCase.id && Date.now() - primed.at < 90000) {
      ids = primed.ids.slice();  // the photos the Mac already read
    } else {
      ids = reviewPhotoIds();  // photos already saved; a fresh still is not worth a round trip before the question
    }
    primed = null;
    askCount += 1;
    setPhotoStatus("Asked: " + String(question).slice(0, 80) + " — answering...", "ok");
    let response = null;
    // The office's own model can answer within this request (a few seconds), so show it working now.
    lookingEl.hidden = false;
    try {
      response = await fetch("/api/reviews", {
        method: "POST",
        headers: authHeaders(true),
        body: JSON.stringify({
          case_id: photoCase.id,
          request_type: requestType,
          question: question,
          photo_ids: ids,
          mic_end_to_send_ms: micEndAt ? Date.now() - micEndAt : undefined,
        }),
      });
    } catch (_err) {
      lookingEl.hidden = !threadWaiting;
      setPhotoStatus("No connection. Your question was not sent.", "error");
      return;
    }
    const data = await response.json().catch(() => ({}));
    trace("sent", response.status + (data.answered ? " answered" : " " + (data.webhook || data.error || "")));
    if (!response.ok) {
      lookingEl.hidden = !threadWaiting;
      setPhotoStatus(data.error || "Could not reach Pump Manager.", "error");
      return;
    }
    $("caption").value = "";
    if (data.answered) {
      // Answered already: read it out now (the voice was started on the server), not at the next thread read.
      asking = false;
      const msg = data.message || {};
      // Every answer is read out, even word for word the same as an earlier one. The Office saves it after this, so
      // it has no id yet: remember the words so the thread doesn't read it a second time.
      if (msg.text && !polled.has(msg.text)) {
        if (data.source === "local_ollama") unmatched.push(msg.text);
        speakManager(msg.text);
      } else if (!speaking) keepTalking();
      reviewProblem = "";
      if (data.handoff) {
        // Qwen handed it to Pump Manager (manuals, client history...). Its answer is read out when it arrives.
        reviewSentAt = Date.now();
        threadWaiting = true;
        lookingEl.hidden = false;
        setPhotoStatus("Pump Manager is working on it. Keep going; its answer will be read out.", "ok");
      } else {
        reviewSentAt = 0;
        threadWaiting = false;
        lookingEl.hidden = true;
        setPhotoStatus("");
      }
    } else if (data.webhook === "error") {
      // The question is on the job, but Pump Manager was not told. Don't pretend it is looking.
      reviewProblem = "Pump Manager wasn't notified. Your question is saved on the job, but no answer is coming yet.";
      reviewSentAt = 0;
      lookingEl.hidden = true;
      setPhotoStatus(reviewProblem, "error", true);
    } else {
      reviewProblem = "";
      reviewSentAt = Date.now();
      threadWaiting = true;
      lookingEl.hidden = false;
      setPhotoStatus("Sent to Pump Manager.", "ok");
    }
    pollThread();
  } finally {
    setBusy(askBtn, false);
    if (asking) {  // not answered here (sent to Pump Manager, or failed): listen again
      asking = false;
      keepTalking();
    }
    showMic();
  }
}

// iPhone only lets a page play sound it started from a tap. The first tap plays a silent clip on the
// read-aloud player (and an empty phone utterance), so answers that arrive later can be heard.
let speechPrimed = false;
// Every tap re-unlocks the player while it is quiet: iPhone can take the unlock back after listening.
function primeSpeech() {
  if (!ttsAudio.paused && !ttsAudio.ended) return;  // Andrew is talking: leave him be
  try {
    ttsAudio.onended = null;
    ttsAudio.onerror = null;
    ttsAudio.src = SILENT_CLIP;
    const played = ttsAudio.play();
    if (played && played.catch) played.catch(() => {});
  } catch (_err) { /* next tap */ }
  if (!speechPrimed && window.speechSynthesis) {
    speechPrimed = true;
    try { window.speechSynthesis.speak(new SpeechSynthesisUtterance("")); } catch (_err) { /* no speech */ }
  }
}
// Any tap counts, so the first answer of the day is heard even if the tech never tapped these buttons.
["click", "touchend"].forEach((type) => document.addEventListener(type, primeSpeech, { capture: true, passive: true }));
["ask", "visit-done", "snap", "thread-open"].forEach((id) => {
  const button = document.getElementById(id);
  if (button) button.addEventListener("click", primeSpeech);
});

function speakManager(text) {
  const mute = $("speech-mute");
  if (!text) return;
  if (mute && mute.checked) { keepTalking(); return; }
  say(text, keepTalking);
}

function threadOpen() { return !threadSheet.hidden; }

function updateBadge(messages, waiting) {
  const unseen = messages.filter((msg) => msg.role === "manager" && !seenIds.has(msg.id)).length;
  if (threadOpen()) {
    messages.forEach((msg) => seenIds.add(msg.id));
    threadBadge.hidden = true;
    return;
  }
  threadBadge.classList.toggle("is-wait", !unseen && !!waiting);
  threadBadge.textContent = unseen ? String(unseen) : "";
  threadBadge.hidden = !unseen && !waiting;
}

function stepRow(msg, step) {
  const row = el("label", "step" + (step.done ? " done" : ""));
  const input = el("input");
  input.type = "checkbox";
  input.checked = !!step.done;
  input.disabled = !!step.done;
  input.addEventListener("change", () => {
    row.classList.add("busy");
    tickStep(msg.id, step.n);
  });
  const tick = el("span", "tick");
  tick.append(icon("check"));
  const text = el("span", "step-text");
  text.append(el("span", "step-n", step.n + "."), document.createTextNode(step.text));
  row.append(input, tick, text);
  return row;
}

function renderThread(thread) {
  const messages = (thread && thread.messages) || [];
  const waiting = !!(thread && thread.waiting);
  threadWaiting = waiting;
  if (!waiting) {
    reviewProblem = "";
    reviewSentAt = 0;
  } else if (!reviewSentAt && !reviewProblem) {
    reviewSentAt = Date.now();  // a wait from before this page loaded: give it the same patience
  }
  // Stop "looking" when the hand-off failed or nothing came back in a few minutes.
  const stalled = waiting && (!!reviewProblem || Date.now() - reviewSentAt > REVIEW_PATIENCE_MS);
  lookingEl.hidden = !waiting || stalled;
  const body = threadEl.parentElement;
  const keep = body.scrollTop;
  // Anything new (a message, a step ticked, "looking" starting or ending) jumps to the latest message.
  const shape = JSON.stringify([messages.map((msg) => [msg.id, (msg.steps || []).filter((step) => step.done).length]), waiting]);
  const changed = shape !== threadShape;
  threadShape = shape;
  threadEl.replaceChildren();
  const firstPaint = !heardThread;
  messages.forEach((msg) => {
    const role = msg.role === "manager" ? "manager" : "tech";
    const box = el("div", "msg " + role + (msg.pending ? " pending" : ""));
    box.append(el("b", "who", msg.role === "manager"
      ? (msg.request_type === "briefing" ? "Pump Manager · pre-arrival briefing"
        : msg.source === "local_ollama" ? "Pump Manager · fast answer" + (msg.saved === false ? " · not saved to the job" : "")
          : "Pump Manager")
      : (msg.device_name || "You")));
    if (msg.request_type === "briefing") box.classList.add("briefing");
    box.append(el("div", "bubble", msg.text || ""));
    const steps = msg.steps || [];
    if (steps.length) {
      const list = el("div", "steps");
      const doneCount = steps.filter((step) => step.done).length;
      const head = el("div", "steps-head");
      head.append(el("span", "", "Steps"), el("span", "", doneCount + " of " + steps.length));
      list.append(head);
      steps.forEach((step) => list.append(stepRow(msg, step)));
      if (msg.role === "manager") {
        const done = el("button", "btn btn-plain steps-done");
        done.type = "button";
        done.append(icon("done"), document.createTextNode("Done"));
        done.addEventListener("click", () => sendReview("followup", "Done"));
        list.append(done);
      }
      box.append(list);
    }
    threadEl.append(box);
    // A briefing that came in before the page was open is still read once, the first time the job is opened.
    const newBriefing = msg.request_type === "briefing" && !briefingHeard(msg.id);
    const aloud = msg.role === "manager" && !spokenIds.has(msg.id) ? unmatched.indexOf(msg.text) : -1;
    if (aloud >= 0) {  // already read out, the moment it was answered
      unmatched.splice(aloud, 1);
      spokenIds.add(msg.id);
    }
    if (msg.role === "manager" && (newBriefing || (!firstPaint && !spokenIds.has(msg.id)))) {
      spokenIds.add(msg.id);
      if (asking) polled.add(msg.text);
      if (msg.request_type === "briefing") {
        markBriefingHeard(msg.id);
        primed = null;  // the briefing is now part of what the Mac reads: read it ahead of the next question
        setTimeout(() => primeAnswer(), 500);
      }
      const spoken = steps.map((step) => "Step " + step.n + ". " + step.text).join(" ");
      speakManager((msg.text || "") + (spoken ? " " + spoken : ""));
    } else if (msg.role === "manager") {
      spokenIds.add(msg.id);
    }
    if (firstPaint) seenIds.add(msg.id);
  });
  if (waiting) {
    const box = el("div", "msg manager pending");
    box.append(el("b", "who", "Pump Manager"));
    const bubble = el("div", "bubble");
    if (stalled) {
      bubble.append(icon("alert"), document.createTextNode(" " + (reviewProblem
        || "No answer yet. Your question is saved on the job, and Pump Manager will see it there.")));
    } else {
      bubble.append(el("span", "spinner"), document.createTextNode(" Pump Manager is looking..."));
    }
    box.append(bubble);
    threadEl.append(box);
  }
  $("thread-empty").hidden = !!threadEl.children.length;
  heardThread = true;
  updateBadge(messages, waiting);
  if (changed || firstPaint) showLatest();
  else body.scrollTop = keep;  // same thread as a second ago: leave the tech where they were reading
}

let threadShape = "";

/** Briefings this phone has read out (message ids), so each is read once even across reloads. */
function briefingsHeard() {
  try { return JSON.parse(localStorage.getItem("pa_briefings_heard") || "[]"); } catch (_err) { return []; }
}
function briefingHeard(id) { return briefingsHeard().includes(id); }
function markBriefingHeard(id) {
  try { localStorage.setItem("pa_briefings_heard", JSON.stringify(briefingsHeard().concat([id]).slice(-50))); } catch (_err) { /* private mode */ }
}

/** The tech picked a job: ask Pump Manager to look it over (manuals, client history, SCADA) before they get there. */
async function askForBriefing(caseId) {
  try {
    const response = await fetch("/api/briefing", {
      method: "POST",
      headers: authHeaders(true),
      body: JSON.stringify({ case_id: caseId }),
    });
    const data = await response.json().catch(() => ({}));
    trace("briefing", data.briefing || response.status);
    if (!photoCase || photoCase.id !== caseId) return;
    if (data.briefing === "requested") {
      setPhotoStatus("Pump Manager is preparing a briefing for this job. It will be read out when it's ready.", "ok");
    }
  } catch (_err) {
    trace("briefing", "no connection");
  }
}

/** Scroll the thread to its newest message (after layout, so a just-opened sheet has its height). */
function showLatest() {
  const body = threadEl.parentElement;
  body.scrollTop = body.scrollHeight;
  requestAnimationFrame(() => { body.scrollTop = body.scrollHeight; });
}

async function tickStep(messageId, n) {
  if (!photoCase) return;
  try {
    await fetch("/api/steps", {
      method: "POST",
      headers: authHeaders(true),
      body: JSON.stringify({ case_id: photoCase.id, message_id: messageId, done: [n] }),
    });
  } catch (_err) {
    setPhotoStatus("No connection. The step was not ticked.", "error");
  }
  pollThread();
}

let pollBusy = false;
async function pollThread() {
  if (!photoCase || !photoConfirmed || pollBusy) return;
  pollBusy = true;
  const caseId = photoCase.id;
  try {
    const response = await fetch("/api/thread?case_id=" + caseId, { headers: authHeaders(false) });
    if (!response.ok) return;
    const data = await response.json();
    if (photoCase && photoCase.id === caseId) renderThread(data.thread || data);
  } catch (_err) {
    /* no signal: the next tick tries again */
  } finally {
    pollBusy = false;
  }
}

function jobTitle(job) {
  return job.client_name || job.pump_name || job.title || "Job";
}

function jobSub(job) {
  const parts = [];
  const pump = job.pump_name || job.title || "";
  if (pump && pump !== jobTitle(job)) parts.push(pump);
  if (job.address || job.site) parts.push(job.address || job.site);
  if (job.id || job.case_id) parts.push("#" + (job.case_id || job.id));
  return parts.join(" · ");
}

function jobLabel(job) {
  return (job.client_name || job.pump_name || job.title || "Job") + (job.address || job.site ? " — " + (job.address || job.site) : "")
    + (job.distance_m != null ? " · " + formatDistance(job.distance_m) : "")
    + (job.id || job.case_id ? " #" + (job.case_id || job.id) : "");
}

/**
 * Set the job photos go on. `pin` is true only for a pick made from the phone's own GPS match
 * while on site: that saves the pump's location. A pick from typed search never saves a pin.
 */
// ---------- Keep the job's SCADA station fresh while the tech is on it (read only) ----------
// The server asks our Mac mini to refresh the station's Argos snapshot about every 15 s for 5 minutes, and only
// for jobs that have a SCADA station. A heartbeat every 2 minutes keeps it going; leaving the job stops it.
let scadaCase = 0;
let scadaTimer = null;
let scadaWatching = false;

async function watchScada(caseId) {
  if (!caseId) return;
  try {
    const response = await fetch("/api/scada/watch", {
      method: "POST", headers: authHeaders(true), body: JSON.stringify({ case_id: caseId }),
    });
    const data = await response.json().catch(() => ({}));
    if (caseId !== scadaCase) return;
    scadaWatching = !!(response.ok && data.watching && data.watching.length);
    if (!scadaWatching && scadaTimer) { clearInterval(scadaTimer); scadaTimer = null; }  // no station: stop asking
  } catch (_err) { /* offline: the next heartbeat tries again */ }
}

function unwatchScada(caseId, leaving) {
  if (!caseId) return;
  const body = JSON.stringify({ case_id: caseId });
  if (leaving && navigator.sendBeacon) {
    navigator.sendBeacon("/api/scada/unwatch", new Blob([body], { type: "application/json" }));
    return;
  }
  fetch("/api/scada/unwatch", { method: "POST", headers: authHeaders(true), body: body, keepalive: true }).catch(() => {});
}

function startScadaWatch(caseId) {
  if (scadaCase && scadaCase !== caseId && scadaWatching) unwatchScada(scadaCase, false);
  if (scadaTimer) clearInterval(scadaTimer);
  scadaCase = caseId;
  scadaWatching = false;
  scadaTimer = setInterval(() => { if (!document.hidden) watchScada(scadaCase); }, 120000);
  watchScada(caseId);
}

window.addEventListener("pagehide", () => { if (scadaWatching) unwatchScada(scadaCase, true); });
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && scadaWatching) watchScada(scadaCase);  // back on the job: refresh at once
});

async function confirmJob(job, options) {
  const pin = !!(options && options.pin);
  photoCase = {
    id: job.case_id || job.id,
    title: job.pump_name || job.title || "",
    client_name: job.client_name || "",
    address: job.address || job.site || "",
  };
  photoConfirmed = true;
  startScadaWatch(photoCase.id);
  heardThread = false;
  reviewSentAt = 0;
  reviewProblem = "";
  spokenIds = new Set();
  unmatched = [];
  polled = new Set();
  seenIds = new Set();
  threadShape = "";
  intervalIds = [];
  tapIds = [];
  threadEl.replaceChildren();
  $("thread-empty").hidden = false;
  confirmFix = lastFix ? { lat: lastFix.lat, lng: lastFix.lng } : null;
  photoJobEl.textContent = jobTitle(photoCase) + (photoCase.title && photoCase.title !== jobTitle(photoCase) ? " · " + photoCase.title : "");
  jobPill.classList.add("is-set");
  jobPill.classList.remove("is-unset");
  placeSheet.hidden = true;
  setPhotoStatus("Photos go on " + jobLabel(photoCase), "ok");
  if (!(options && options.quiet)) showLoaded(jobTitle(photoCase), jobSub(photoCase));
  if (!voiceEnabled && !(options && options.quiet)) startConversation();
  // Voice, when it is on and connected, gets the same property. Nothing waits on it.
  send({ type: "select_property", case_id: photoCase.id, q: photoCase.client_name || "", site: photoCase.address || "" });
  if (pin && lastFix) {
    fetch("/api/sites/confirm", {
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
    }).catch(() => {});
  }
  pollThread();
  askForBriefing(photoCase.id);
  setTimeout(() => primeAnswer(), 2500);  // the camera has a still by then: the first question is quick too
}

function showLoaded(title, sub, extra) {
  const line = el("span", "loaded-line");
  line.append(icon("check"), document.createTextNode("Loaded " + title));
  const parts = [line];
  const detail = [sub, extra].filter(Boolean).join(" · ");
  if (detail) parts.push(el("span", "loaded-sub", detail));
  loadedEl.replaceChildren(...parts);
}

function clearJob(message) {
  photoConfirmed = false;
  photoCase = null;
  confirmFix = null;
  photoJobEl.textContent = "No pump confirmed";
  jobPill.classList.remove("is-set");
  jobPill.classList.add("is-unset");
  lookingEl.hidden = true;
  threadBadge.hidden = true;
  if (message) setPhotoStatus(message, "error", true);
}

function showMatches(data) {
  placeAlts.replaceChildren();
  const job = data.job;
  const alts = data.alternatives || [];
  if (job) {
    whereEl.textContent = (data.matched ? "Best match" : "Nearest place") + (job.distance_m != null ? " · " + formatDistance(job.distance_m) : "");
    const best = el("div", "best-card");
    best.append(el("span", "eyebrow", data.matched ? "You're here" : "Closest pump"));
    best.append(el("span", "best-title", jobTitle(job)));
    const sub = jobSub(job);
    if (sub) best.append(el("span", "best-sub", sub));
    const go = el("button", "btn btn-primary btn-block best");
    go.type = "button";
    go.append(icon("check"), document.createTextNode("Confirm this pump"));
    go.addEventListener("click", () => confirmJob(job, { pin: true }));
    best.append(go);
    placeAlts.append(best);
  } else {
    whereEl.textContent = data.message || "Search for the job.";
  }
  if (alts.length) placeAlts.append(el("p", "alts-label", "Other pumps nearby"));
  alts.forEach((alt) => {
    const button = pickButton(jobTitle(alt), jobSub(alt) || (alt.case_id ? "" : "No open job"),
      alt.distance_m != null ? formatDistance(alt.distance_m) : "",
      alt.case_id ? () => confirmJob(alt, { pin: true }) : null);
    placeAlts.append(button);
  });
}

async function refreshMatch() {
  if (!lastFix || photoConfirmed) return;
  const tokenNow = ++matchToken;
  let response = null;
  try {
    response = await fetch("/api/locate", {
      method: "POST",
      headers: authHeaders(true),
      body: JSON.stringify({ lat: lastFix.lat, lng: lastFix.lng }),
    });
  } catch (_err) {
    if (tokenNow === matchToken) whereEl.textContent = "No connection. Search for the job below.";
    return;
  }
  if (tokenNow !== matchToken || photoConfirmed) return;
  const data = await response.json().catch(() => ({}));
  showMatches(data);
}

function onFix(pos) {
  const fix = { lat: pos.coords.latitude, lng: pos.coords.longitude };
  const moved = !lastFix || haversineM(lastFix, fix) > 30;
  lastFix = fix;
  if (photoConfirmed && confirmFix && haversineM(confirmFix, fix) > 150) {
    clearJob("You moved. Confirm the pump again.");
    openPlaceSheet();
  }
  if (!photoConfirmed && moved) refreshMatch();
}

function startFix() {
  if (!navigator.geolocation || photoWatch != null) return;
  if (!lastFix) whereEl.textContent = "Finding where you are...";
  photoWatch = navigator.geolocation.watchPosition(onFix, () => {
    whereEl.textContent = "Location is off. Search for the job, then tap it.";
  }, { enableHighAccuracy: true, maximumAge: 10000, timeout: 20000 });
}

function stopFix() {
  if (photoWatch != null && navigator.geolocation) navigator.geolocation.clearWatch(photoWatch);
  photoWatch = null;
}

// The first time, ask for the camera and the microphone together: one prompt instead of two, and the phone
// keeps the microphone answer for hands-free talk. The microphone track is let go at once (no recording).
let micAsked = false;
async function startPhotoCamera() {
  if (photoStream) return;
  const video = { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } };
  let stream = null;
  if (!micAsked) {
    micAsked = true;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video, audio: true });
      stream.getAudioTracks().forEach((track) => { track.stop(); stream.removeTrack(track); });
    } catch (_err) {
      stream = null;  // microphone refused: still try the camera alone
    }
  }
  photoStream = stream || await navigator.mediaDevices.getUserMedia({ video, audio: false });
  photoPreview.srcObject = photoStream;
  photoStream.getVideoTracks().forEach((track) => {
    track.addEventListener("ended", () => reviveCamera());
    track.addEventListener("unmute", () => reviveCamera());
  });
  await photoPreview.play();
}

// ---------- Camera watchdog ----------
// iPhone pauses or cuts the camera when speech recognition takes the microphone, when sound plays, or when
// the app comes back from the background, and the picture freezes. Resume a paused picture; restart a
// camera whose feed was ended or interrupted. Never while the phone is listening (that would cut it off).
let camRevivedAt = 0;
let camLastTime = -1;
let camStillSince = 0;

function cameraCut() {
  const track = photoStream && photoStream.getVideoTracks()[0];
  return !track || track.readyState === "ended" || track.muted;
}

async function reviveCamera() {
  if (photoPane.hidden || document.visibilityState !== "visible" || recognizer || !camBlocked.hidden) return;
  if (photoStream && !cameraCut()) {
    if (photoPreview.paused) { try { await photoPreview.play(); } catch (_err) { /* next check */ } }
    return;
  }
  if (Date.now() - camRevivedAt < 3000) return;
  camRevivedAt = Date.now();
  if (photoStream) photoStream.getTracks().forEach((track) => track.stop());
  photoStream = null;
  photoPreview.srcObject = null;
  try {
    await startPhotoCamera();
  } catch (_err) {
    camBlocked.hidden = false;
    $("snap").disabled = true;
  }
}

setInterval(() => {
  if (photoPane.hidden || document.visibilityState !== "visible" || recognizer || !photoStream) {
    camStillSince = 0;
    return;
  }
  const now = photoPreview.currentTime;
  const stuck = photoPreview.paused || cameraCut() || now === camLastTime;
  camLastTime = now;
  if (!stuck) { camStillSince = 0; return; }
  if (!camStillSince) { camStillSince = Date.now(); return; }
  if (Date.now() - camStillSince >= 2000) {
    camStillSince = 0;
    reviveCamera();
  }
}, 1000);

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

async function openCamera() {
  try {
    await startPhotoCamera();
    camBlocked.hidden = true;
    $("snap").disabled = false;
    setPhotoStatus("Live camera. A still is saved every " + photoCfg.photo_interval_s + " seconds when the picture changes.");
  } catch (err) {
    camBlocked.hidden = false;
    $("snap").disabled = true;
    setPhotoStatus("Camera permission was blocked.", "error");
  }
}

function setTab(name) {
  $("tab-talk").classList.toggle("on", name === "talk");
  photoOpen.classList.toggle("on", name === "photos");
  if (name === "talk") $("tab-talk").setAttribute("aria-current", "page");
  else $("tab-talk").removeAttribute("aria-current");
  if (name === "photos") photoOpen.setAttribute("aria-current", "page");
  else photoOpen.removeAttribute("aria-current");
}

function openPlaceSheet() {
  closeThread();
  talking = false;
  stopListening();
  // Voice off is one page: the sheet only closes back to the camera once a job is picked.
  $("place-close").hidden = !voiceEnabled && !photoConfirmed;
  placeSheet.hidden = false;
  if (!photoConfirmed) refreshMatch();
  loadDirectory();
}

function closePhotos() {
  photoPane.hidden = true;
  setTab("talk");
  stopPhotoCamera();
  stopFix();
  if (photoPoll) clearInterval(photoPoll);
  photoPoll = null;
  closeThread();
}

async function openPhotos() {
  photoPane.hidden = false;
  setTab("photos");
  if (!photoConfirmed) {
    clearJob("");
    openPlaceSheet();
  }
  try {
    const cfg = await fetch("/api/config").then((r) => r.json());
    photoCfg = {
      photo_interval_s: cfg.photo_interval_s || 5,
      photo_review_recent: cfg.photo_review_recent || 3,
      photo_dup_threshold: cfg.photo_dup_threshold || 18,
    };
  } catch (_err) { /* defaults stand */ }
  await openCamera();
  startPhotoTimer();
  startFix();
  if (photoPoll) clearInterval(photoPoll);
  // Every second while Pump Manager is working on an answer, so it shows the moment it lands; every 4 s otherwise.
  let pollTick = 0;
  photoPoll = setInterval(() => {
    pollTick += 1;
    if (document.visibilityState !== "visible") return;
    if (threadWaiting || pollTick % 4 === 0) pollThread();
  }, 1000);
  pollThread();
}

photoOpen.addEventListener("click", () => {
  if (photoPane.hidden) openPhotos();
  else closePhotos();
});
$("tab-talk").addEventListener("click", () => { if (!photoPane.hidden) closePhotos(); });
$("photo-close").addEventListener("click", closePhotos);
$("cam-retry").addEventListener("click", openCamera);
jobPill.addEventListener("click", openPlaceSheet);
$("place-close").addEventListener("click", () => {
  if (photoConfirmed) placeSheet.hidden = true;
  else closePhotos();
});

function openThread() {
  if (!photoConfirmed) {
    setPhotoStatus("Confirm the pump first.", "error");
    openPlaceSheet();
    return;
  }
  threadSheet.hidden = false;
  $("thread-composer-slot").append($("mic-state"), composer);
  threadBadge.hidden = true;
  showLatest();
  pollThread();
}

function closeThread() {
  if (threadSheet.hidden) return;
  threadSheet.hidden = true;
  document.querySelector(".cam-bottom").prepend($("mic-state"), composer);
}
$("thread-open").addEventListener("click", () => { if (threadOpen()) closeThread(); else openThread(); });
$("thread-close").addEventListener("click", closeThread);

document.addEventListener("visibilitychange", () => {
  if (photoPane.hidden) return;
  // Keep the location watch running in the background (the phone pauses it): stopping and starting it again
  // made iPhone ask for location every time the app came back.
  if (document.visibilityState === "visible") { startFix(); setTimeout(reviveCamera, 300); }
});

$("snap").addEventListener("click", () => {
  const snap = $("snap");
  snap.classList.add("is-flash");
  setTimeout(() => snap.classList.remove("is-flash"), 150);
  uploadStill("tap", true).catch((err) => {
    setPhotoStatus(err && err.message ? err.message : "Photo was not saved.", "error");
  });
});

$("roll").addEventListener("change", async (event) => {
  const file = event.target.files && event.target.files[0];
  event.target.value = "";
  if (!file) return;
  if (file.type && file.type.startsWith("video/")) {
    setPhotoStatus("Video is not saved. Choose a photo.", "error");
    return;
  }
  if (!photoConfirmed || !photoCase) {
    setPhotoStatus("Confirm the pump before a photo is saved.", "error");
    openPlaceSheet();
    return;
  }
  setPhotoStatus("Saving the photo...", "", true);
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
        caption: $("caption").value.trim(),
        source: "upload",
        lat: lastFix ? lastFix.lat : null,
        lng: lastFix ? lastFix.lng : null,
      }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      setPhotoStatus(data.error || "Photo was not saved.", "error");
      return;
    }
    const id = data.photo_id || (data.photo && data.photo.id);
    if (id) tapIds.push(id);
    setPhotoStatus("Photo from the camera roll saved.", "ok");
  } catch (_err) {
    setPhotoStatus("That photo could not be read. Choose a JPEG.", "error");
  }
});

// ---------- Hands-free talk (voice off) ----------
// Pick the client and Andrew says "Hi, how can I help?", then the phone listens. What the tech says goes to
// Pump Manager as a question with this visit's photos; the answer is read aloud, then it listens again.
// Silence ends the loop; the mic button starts it again. Uses the phone's own speech recognition.
const Recognizer = window.SpeechRecognition || window.webkitSpeechRecognition;
let talking = false;   // hands-free loop on
let recognizer = null;

let micWanted = localStorage.getItem("pa_mic") !== "0";  // on unless the tech turned it off
let asking = false;
let quickEnds = 0;
let stuckCount = 0;     // listens in a row that heard nothing for 10 s      // listening that ended at once, in a row
let micStopped = false; // the phone kept refusing to listen: say so plainly  // a question is on its way: don't listen (desk noise would become a second question)

function micOn(on) {
  $("dictate").classList.toggle("is-on", !!on);
  $("dictate").classList.toggle("is-off", !micWanted);
  $("dictate").setAttribute("aria-label", micWanted ? "Turn the microphone off" : "Turn the microphone on");
  showMic();
}

/** One clear line above the text box: is the phone listening right now, and if not, why not. */
function showMic() {
  const pill = $("mic-state");
  if (!pill) return;
  let state = "off";
  let text = "Mic off · tap the mic to talk";
  if (recognizer) { state = "on"; text = "Listening · just talk"; }
  else if (!micWanted) { /* off */ }
  else if (micStopped && !talking) { state = "stopped"; text = "Mic stopped · tap the mic to restart"; }
  else if (!ttsAudio.paused && !ttsAudio.ended && ttsAudio.src !== SILENT_CLIP) { state = "wait"; text = "Answering out loud"; }
  else if (asking) { state = "wait"; text = "Getting the answer..."; }
  else if (document.activeElement === $("caption")) { state = "wait"; text = "Mic paused while you type"; }
  else if (talking) { state = "wait"; text = "Mic on"; }
  else { state = "wait"; text = "Mic on · tap the mic to start"; }
  if (pill.textContent !== text) trace("mic-pill", text);
  pill.dataset.state = state;
  pill.textContent = text;
}

function stopListening() {
  const r = recognizer;
  recognizer = null;
  micOn(false);
  if (r) { r.onend = null; try { r.abort(); } catch (_err) { /* already stopped */ } }
}

function startConversation() {
  talking = micWanted;
  setPhotoStatus("Hi, how can I help?", "ok");
  say("Hi, how can I help?", listen);
}

/** After Pump Manager's answer is read: listen again if the tech is talking hands-free. */
function keepTalking() {
  // A short pause first: iPhone needs a moment to switch from playing the answer to recording, or it can
  // start "listening" and hear nothing at all (seen in the trace: no words, no end, for over a minute).
  if (talking && !voiceEnabled) setTimeout(listen, 600);
}

function listen() {
  if (!talking || !micWanted || !photoConfirmed || recognizer || asking) return;
  if (speaking) { trace("mic-wait", "voice playing"); return; }  // it listens again once the reply ends
  if (document.activeElement === $("caption")) { trace("mic-skip", "text box focused"); showMic(); return; }
  if (!Recognizer) {
    talking = false;
    setPhotoStatus("Type your question, or tap the mic on the keyboard.");
    return;
  }
  const r = new Recognizer();
  r.lang = "en-US";
  r.interimResults = true;
  r.continuous = false;
  let heard = "";
  let refused = false;
  let lastSound = Date.now();
  let finished = false;
  r.onresult = (ev) => {
    if (document.activeElement === $("caption")) return;  // the tech is typing: never overwrite it
    if (!heard) { primeAnswer(); trace("mic-hearing"); stuckCount = 0; }  // they started talking: get the Mac reading now
    heard = Array.from(ev.results).map((res) => res[0].transcript).join(" ").trim();
    $("caption").value = micText = heard;
    lastSound = Date.now();
  };
  // Watchdog: iPhone sometimes never ends a listen. Heard words then ~1.3 s of quiet: that's the question, send it.
  // A pause inside a sentence is usually under a second, so 1.3 s still waits for the rest of the thought.
  // Nothing at all for 7 s: the mic is stuck; start it again.
  const watchdog = setInterval(() => {
    if (recognizer !== r || finished) { clearInterval(watchdog); return; }
    const quiet = Date.now() - lastSound;
    if (heard && quiet > 1300) {
      trace("mic-watchdog", "no end after speech; sending");
      clearInterval(watchdog);
      try { r.stop(); } catch (_err) { /* already stopping */ }
      setTimeout(() => {  // stop() didn't bring onend: finish it ourselves
        if (finished) return;
        r.onend();
        // It is still running, and an open mic drops AirPods to call quality while the answer plays.
        try { r.abort(); } catch (_err) { /* already stopped */ }
      }, 350);
    } else if (!heard && quiet > 7000) {  // iPhone ends a silent listen itself within ~5 s: past 7 s it is hung
      stuckCount += 1;
      trace("mic-watchdog", "stuck: nothing heard for 7 s (" + stuckCount + ")");
      clearInterval(watchdog);
      finished = true;
      r.onend = null;
      try { r.abort(); } catch (_err) { /* already stopped */ }
      recognizer = null;
      if (stuckCount >= 8) {  // ~1 minute of a mic that hears nothing: say so instead of pretending to listen
        talking = false;
        micStopped = true;
        stuckCount = 0;
        setPhotoStatus("The mic isn't hearing you. Tap the mic to try again, or type.", "error", true);
        micOn(false);
        return;
      }
      micOn(false);
      setTimeout(listen, 400);
    }
  }, 200);
  r.onerror = (ev) => {
    trace("mic-error", ev.error + (ev.message ? " " + ev.message : ""));
    if (ev.error === "not-allowed" || ev.error === "service-not-allowed") refused = true;
  };
  r.onend = () => {
    if (finished) return;
    finished = true;
    r.onresult = null;  // a late word must not land in the box after the question has gone
    clearInterval(watchdog);
    trace("mic-end", heard ? "heard: " + heard : "nothing heard");
    recognizer = null;
    micOn(false);
    setTimeout(reviveCamera, 300);  // listening can pause the camera on iPhone
    if (refused) {
      talking = false;
      setPhotoStatus("Allow the microphone, then tap the mic to talk.", "error", true);
      return;
    }
    if (heard && talking) {
      lastMicEndAt = Date.now();
      setPhotoStatus("You: " + heard);
      const kind = threadEl.querySelector(".msg:not(.pending)") ? "followup" : "ask";
      sendReview(kind, heard);
      return;
    }
    // Silence: the phone stops on its own after a few seconds, so start again. The mic stays on until the
    // tech turns it off (unless it keeps failing at once, then wait for a tap).
    if (talking && micWanted) {
      const quick = Date.now() - startedAt < 1500;
      quickEnds = quick ? quickEnds + 1 : 0;
      if (quickEnds <= 3) {  // iPhone sometimes stops at once (e.g. right after audio): try again, a bit later each time
        setTimeout(() => { if (ttsAudio.paused || ttsAudio.ended) listen(); }, quick ? 700 * quickEnds : 250);
        return;
      }
      trace("mic-gave-up", "stopped at once 4 times");
      micStopped = true;
    }
    talking = false;
    quickEnds = 0;
    setPhotoStatus("The mic stopped. Tap the mic to talk.", micStopped ? "error" : undefined, micStopped);
    showMic();
  };
  const startedAt = Date.now();
  try {
    audioMode("auto");
    r.start();
    trace("mic-start");
    micStopped = false;
    recognizer = r;
    micOn(true);
    setPhotoStatus("Listening...");
  } catch (err) {
    trace("mic-start-failed", err && err.message);
    talking = false;
    micOn(false);
    setPhotoStatus("Tap the mic to talk.");
  }
}

$("dictate").addEventListener("click", () => {
  primeSpeech();
  if (micWanted && (recognizer || talking)) {  // on: turn it off, and remember
    micWanted = false;
    localStorage.setItem("pa_mic", "0");
    talking = false;
    stopListening();
    setPhotoStatus("Mic off. Tap the mic to talk.");
    return;
  }
  micWanted = true;
  localStorage.setItem("pa_mic", "1");
  if (!photoConfirmed) {
    setPhotoStatus("Pick the client first.", "error");
    openPlaceSheet();
    return;
  }
  stopSpeech();
  talking = true;
  listen();
});

$("ask").addEventListener("click", () => {
  const text = $("caption").value.trim();
  if (!text) {
    setPhotoStatus("Type or speak the question first.", "error");
    $("caption").focus();
    return;
  }
  const kind = (threadEl.querySelector(".msg:not(.pending)")) ? "followup" : "ask";
  sendReview(kind, text);
});

// Typing takes over from the mic: stop listening, so desk noise isn't sent and the typed words aren't replaced.
let micText = "";  // what the mic last wrote into the box
function typingNow() {
  primeAnswer();
  if (!recognizer) { showMic(); return; }
  stopListening();  // paused, not off: it listens again once the box is left
  if (micText && $("caption").value.trim() === micText) $("caption").value = "";  // drop what the mic heard
  micText = "";
  setPhotoStatus("Type your question, then tap send.");
}
$("caption").addEventListener("focus", typingNow);
$("caption").addEventListener("input", typingNow);
$("caption").addEventListener("blur", () => {
  setTimeout(() => { if (ttsAudio.paused || ttsAudio.ended) listen(); showMic(); }, 300);
});
["play", "playing", "pause", "ended"].forEach((type) => ttsAudio.addEventListener(type, showMic));

$("caption").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    $("ask").click();
  }
});

$("visit-done").addEventListener("click", () => {
  const text = $("caption").value.trim();
  sendReview("visit_done", text || "Visit done");
});

$("speech-mute").addEventListener("change", (event) => {
  localStorage.setItem("pa_speech_mute", event.target.checked ? "1" : "0");
  if (event.target.checked) stopSpeech();
});
if (localStorage.getItem("pa_speech_mute") === "1") $("speech-mute").checked = true;

// ---------- Typed client search on the confirm screen ----------
// The phone holds every client, property and pump (GET /api/directory) and matches as you type:
// partial names, missing letters, swapped letters ("rosa" or "cors" finds Corsa).
// A pick here sets the job but never saves a GPS pin.

let directory = null;
let directoryLoading = null;
let directoryError = "";
let searchSeq = 0;
let searchTimer = null;

function norm(text) {
  return String(text || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
    .replace(/&/g, " and ").replace(/[^a-z0-9]+/g, " ").trim();
}

/** Fewest edits (insert, delete, change, swap two letters) to find `q` somewhere inside `t`. */
function editsToFind(q, t) {
  const m = q.length, n = t.length;
  if (!m) return 0;
  let prev2 = null;
  let prev = new Array(n + 1).fill(0);
  for (let i = 1; i <= m; i++) {
    const cur = new Array(n + 1);
    cur[0] = i;
    for (let j = 1; j <= n; j++) {
      const cost = q[i - 1] === t[j - 1] ? 0 : 1;
      let v = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost);
      if (prev2 && j > 1 && q[i - 1] === t[j - 2] && q[i - 2] === t[j - 1]) v = Math.min(v, prev2[j - 2] + 1);
      cur[j] = v;
    }
    prev2 = prev;
    prev = cur;
  }
  return Math.min.apply(null, prev);
}

function allowedEdits(word) {
  if (word.length <= 3) return 0;
  if (word.length <= 5) return 1;
  if (word.length <= 8) return 2;
  return 3;
}

/** Cost of one typed word against one field: 0 word start, 0.5 inside a word, 1+ per typo. */
function wordCost(word, field) {
  if (!field) return Infinity;
  if (field.startsWith(word) || field.includes(" " + word)) return 0;
  if (field.includes(word)) return 0.5;
  const squashed = field.replace(/ /g, "");
  if (squashed.includes(word)) return 0.6;
  const edits = editsToFind(word, squashed);
  return edits <= allowedEdits(word) ? 1 + edits : Infinity;
}

function scoreEntry(words, entry) {
  let total = 0;
  for (const word of words) {
    const best = Math.min(
      wordCost(word, entry._client),
      wordCost(word, entry._account),
      wordCost(word, entry._pump) + 0.2,
      wordCost(word, entry._address) + 0.4,
      entry._case === word ? 0 : Infinity,
    );
    if (best === Infinity) return Infinity;
    total += best;
  }
  return total;
}

function loadDirectory(force) {
  if (directoryLoading) return directoryLoading;
  if (directory && !force) return Promise.resolve(directory);
  directoryLoading = fetch("/api/directory", { headers: authHeaders(false) })
    .then((response) => response.json().then((data) => ({ ok: response.ok, data })))
    .then(({ ok, data }) => {
      directoryError = ok ? (data.error || "") : (data.error || "Could not load clients.");
      const list = (data && data.pumps) || [];
      directory = list.map((item) => ({
        ...item,
        _client: norm(item.client_name),
        _account: norm(item.account_name),
        _pump: norm(item.pump_name),
        _address: norm(item.address),
        _case: item.case_id ? String(item.case_id) : "",
      }));
      return directory;
    })
    .catch(() => {
      directoryError = "No connection. Search needs signal.";
      return directory;
    })
    .finally(() => {
      directoryLoading = null;
      const q = $("photo-property").value.trim();
      if (q && !placeSheet.hidden) runSearch(q);
    });
  return directoryLoading;
}

function groupResults(scored) {
  const groups = new Map();
  scored.forEach(({ entry, score }) => {
    const key = entry._client || entry._address || "job " + entry.case_id;
    let group = groups.get(key);
    if (!group) {
      group = { name: entry.client_name || entry.address || "Job", score, items: [], addresses: new Set() };
      groups.set(key, group);
    }
    group.score = Math.min(group.score, score);
    group.items.push({ entry, score });
    if (entry.address) group.addresses.add(entry.address);
  });
  return Array.from(groups.values()).sort((a, b) => a.score - b.score || a.name.localeCompare(b.name));
}

function highlight(text, words) {
  const span = el("span");
  const lower = String(text || "").toLowerCase();
  let at = -1, len = 0;
  for (const word of words) {
    const i = lower.indexOf(word);
    if (i >= 0 && word.length > len) { at = i; len = word.length; }
  }
  if (at < 0) { span.textContent = text; return span; }
  span.append(document.createTextNode(text.slice(0, at)), el("mark", "", text.slice(at, at + len)), document.createTextNode(text.slice(at + len)));
  return span;
}

function pumpButton(entry, words) {
  const button = el("button", "pump");
  button.type = "button";
  button.append(icon("drop"));
  const text = el("span", "pump-text");
  const name = el("span", "pump-name");
  name.append(highlight(entry.pump_name || "Pump job", words));
  text.append(name);
  const bits = [];
  if (entry.address) bits.push(entry.address);
  if (entry.case_id) bits.push("#" + entry.case_id);
  if (entry.pinned) bits.push("GPS pinned");
  if (bits.length) text.append(el("span", "pump-sub", bits.join(" · ")));
  button.append(text);
  if (entry.case_id) {
    button.append(el("span", "pump-go", "Use"));
    button.addEventListener("click", () => {
      confirmJob({
        case_id: entry.case_id,
        pump_name: entry.pump_name,
        client_name: entry.client_name,
        address: entry.address,
      }, { pin: false });
    });
  } else {
    button.disabled = true;
    button.append(el("span", "pump-sub", "No open job"));
  }
  return button;
}

function renderGroups(groups, words) {
  photoResults.replaceChildren();
  groups.slice(0, 8).forEach((group) => {
    const li = el("li", "result");
    const head = el("div", "result-head");
    head.append(el("span", "row-ic tint-gray"));
    head.firstChild.append(icon("person"));
    const text = el("div", "row-text");
    const name = el("span", "result-name");
    name.append(highlight(group.name, words));
    text.append(name);
    const addrs = Array.from(group.addresses).filter((addr) => addr !== group.name);
    const pumpCount = group.items.length;
    const summary = (addrs.length > 1 ? addrs.length + " properties · " : addrs.length ? addrs[0] + " · " : "")
      + pumpCount + (pumpCount === 1 ? " pump" : " pumps");
    text.append(el("span", "result-addr", summary));
    head.append(text);
    li.append(head);
    const items = group.items.sort((a, b) => (b.entry.case_id ? 1 : 0) - (a.entry.case_id ? 1 : 0) || a.score - b.score);
    items.slice(0, 6).forEach(({ entry }) => li.append(pumpButton(entry, words)));
    if (items.length > 6) li.append(el("p", "result-more", "+" + (items.length - 6) + " more pumps. Type more of the name."));
    photoResults.append(li);
  });
}

/** Server search for things the directory does not hold (PO, invoice numbers, notes). */
async function serverSearch(q, seq) {
  let data = {};
  try {
    const response = await fetch("/api/properties?q=" + encodeURIComponent(q), { headers: authHeaders(false) });
    data = await response.json().catch(() => ({}));
  } catch (_err) {
    data = { error: "No connection. Search needs signal." };
  }
  if (seq !== searchSeq) return;
  photoResults.replaceChildren();
  (data.jobs || []).forEach((job) => {
    const li = el("li");
    li.append(pickButton(jobTitle(job), jobSub(job), "", () => confirmJob(job, { pin: false })));
    photoResults.append(li);
  });
  if (data.error) photoResults.append(stateRow(data.error, "error"));
  else if (!photoResults.children.length) photoResults.append(stateRow("No client, property or pump matches “" + q + "”."));
}

function runSearch(raw) {
  const seq = ++searchSeq;
  const q = norm(raw);
  if (!q) {
    photoResults.replaceChildren();
    return;
  }
  if (!directory) {
    if (directoryLoading) {
      photoResults.replaceChildren(stateRow("Loading clients", "loading"));
      return;
    }
    photoResults.replaceChildren(stateRow("Searching", "loading"));
    serverSearch(raw.trim(), seq);
    return;
  }
  const words = q.split(" ").filter(Boolean);
  const scored = [];
  directory.forEach((entry) => {
    const score = scoreEntry(words, entry);
    if (score !== Infinity) scored.push({ entry, score });
  });
  scored.sort((a, b) => a.score - b.score);
  if (scored.length) {
    renderGroups(groupResults(scored.slice(0, 60)), words);
    if (directoryError) photoResults.append(stateRow(directoryError, "error"));
    return;
  }
  photoResults.replaceChildren(stateRow("Searching", "loading"));
  serverSearch(raw.trim(), seq);
}

$("photo-property").addEventListener("focus", () => {
  // Keep the field and its first results above the keyboard.
  const form = $("photo-search-form");
  setTimeout(() => form.scrollIntoView({ block: "start", behavior: "smooth" }), 250);
});

$("photo-property").addEventListener("input", (event) => {
  if (searchTimer) clearTimeout(searchTimer);
  const value = event.target.value;
  searchTimer = setTimeout(() => runSearch(value), 120);
});

$("photo-search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (searchTimer) clearTimeout(searchTimer);
  const input = $("photo-property");
  input.blur();
  runSearch(input.value);
});
