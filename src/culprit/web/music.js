// Scene music: the pack's default track loops everywhere outside the trial (from the start tap
// through the opening and the investigation, and again on the result screen); its trial track
// takes over in court, with optional tracks for interrogation and story debates. One element plays them all: iOS lets
// a page start audio only inside a tap, and an element that has played once may then switch tracks
// from code. Without a default track, the start tap plays the element once silently instead.
// Mute and volume are the viewer's own settings, kept apart (hud.js loadValue): unmuting brings back
// the volume the bar was at, and a bar taken down to nothing shows as muted.
const music = new Audio();
music.loop = true;

const MUTE_KEY = "culprit.muted";
const VOLUME_KEY = "culprit.volume";
const VOLUME_STEPS = 10;
// The bar's steps are squared into the element's volume, so each step sounds about as big as the
// last; step 7 (0.49) keeps the half volume the music always played at.
const VOLUME_DEFAULT = 7;

// iOS keeps the volume under the hardware buttons: HTMLMediaElement.volume cannot be set there and
// always reads 1 (Apple, Safari HTML5 Audio and Video Guide, "Volume Control in JavaScript"). The bar
// is hidden where a set volume does not read back, so it never pretends to work. Routing the music
// through a Web Audio GainNode would reach the volume there, but on iOS Web Audio is silenced by the
// ring switch unless navigator.audioSession says otherwise, and an AudioContext of a Home Screen app
// can stay silent after coming back from the background (WebKit bugs 264473, 261554, 291892): it
// would risk the music itself on the phones this game is played on. The mute switch works everywhere.
const volumeSettable = (() => {
  const probe = new Audio();
  probe.volume = 0.5;
  return probe.volume === 0.5;
})();

function loadVolume() {
  const stored = loadValue(VOLUME_KEY);
  if (stored === null) return VOLUME_DEFAULT;
  const level = Number(stored);
  if (Number.isInteger(level) && level >= 0 && level <= VOLUME_STEPS) return level;
  console.warn(`${VOLUME_KEY} holds ${JSON.stringify(stored)}, not a step from 0 to ${VOLUME_STEPS}`);
  return VOLUME_DEFAULT;
}

let musicMuted = loadSwitch(MUTE_KEY);
let musicVolume = loadVolume();
let audibleVolume = musicVolume || VOLUME_DEFAULT; // where unmuting returns to once the bar is at 0

function musicSilent() {
  return musicMuted || (volumeSettable && musicVolume === 0);
}

function applyMusic() {
  music.muted = musicSilent();
  if (volumeSettable) music.volume = (musicVolume / VOLUME_STEPS) ** 2;
}

const volumeBar = document.querySelector("#settings .vol");
volumeBar.innerHTML = Array.from({ length: VOLUME_STEPS }, (_, i) => `<i style="--i:${i}"></i>`).join("");
volumeBar.hidden = !volumeSettable;

function renderMute() {
  const silent = musicSilent();
  document.getElementById("mute").classList.toggle("muted", silent);
  const toggle = document.querySelector("#settings .mute-switch");
  toggle.classList.toggle("muted", silent);
  toggle.setAttribute("aria-pressed", String(silent));
  volumeBar.classList.toggle("muted", musicMuted);
  volumeBar.setAttribute("aria-valuenow", String(musicVolume));
  [...volumeBar.children].forEach((cell, i) => cell.classList.toggle("on", i < musicVolume));
}

function saveSound() {
  storeSwitch(MUTE_KEY, musicMuted);
  storeValue(VOLUME_KEY, String(musicVolume));
  applyMusic();
  renderMute();
}

function toggleMute() {
  if (musicSilent()) {
    musicMuted = false;
    if (musicVolume === 0) musicVolume = audibleVolume;
  } else musicMuted = true;
  saveSound();
}

// Setting the bar is turning the music to that volume, so it also unmutes.
function setVolume(level) {
  if (!volumeSettable) return;
  level = Math.max(0, Math.min(VOLUME_STEPS, level));
  if (level === musicVolume && !musicMuted) return;
  musicVolume = level;
  musicMuted = false;
  if (level > 0) audibleVolume = level;
  saveSound();
}

// One step up or down (for a keyboard binding).
function stepVolume(delta) {
  setVolume(musicVolume + delta);
}

let musicScene = null;

function resolveMusicScene(scene) {
  if (state.music[scene]) return scene;
  if (["climax", "deduction", "suspense"].includes(scene) && state.music.trial) return "trial";
  return scene;
}

function playScene(scene) {
  const src = state.music[scene];
  musicScene = scene;
  if (!src) { music.pause(); return; }
  if (!music.src.endsWith(src)) music.src = src;
  else if (!music.paused) return; // already playing this scene's track
  music.currentTime = 0;
  applyMusic();
  music.play().catch((e) => console.warn(`${scene} music did not start`, e));
}

// The trial's track for a round. A pack without an interrogation track keeps the trial track through it.
function trialScene(phase) {
  return phase === "interrogation" && state.music.interrogation ? "interrogation" : "trial";
}

// Called inside the start tap.
function unlockMusic() {
  if (state.music.default) return playScene("default");
  if (!state.music.trial) return;
  music.src = state.music.trial;
  music.muted = true;
  music.play().then(() => { music.pause(); applyMusic(); },
    (e) => console.warn("music unlock refused", e));
}

// The bar is set by pressing a step or dragging across it; the bar's padding left of the first step
// is volume 0.
function volumeAt(ev) {
  return [...volumeBar.children].filter((cell) => cell.getBoundingClientRect().left <= ev.clientX).length;
}

volumeBar.onpointerdown = (ev) => {
  volumeBar.setPointerCapture(ev.pointerId);
  setVolume(volumeAt(ev));
  volumeBar.onpointermove = (move) => setVolume(volumeAt(move));
};
volumeBar.onpointerup = volumeBar.onpointercancel = () => { volumeBar.onpointermove = null; };
document.querySelector("#settings .mute-switch").onclick = toggleMute;
applyMusic();
renderMute();

// Lightweight retro dot SFX + dramatic glass-shatter synthesis via Web Audio API: never touches the <audio>
// BGM pipeline, respects mute/volume, and fails silently if the browser blocks audio contexts.
let sfxCtx = null;
let sfxNoiseBuf = null;
let shatterNodes = [];
let lastSfxAt = -1;

function getSfxCtx() {
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!AudioCtx) return null;
  if (!sfxCtx) sfxCtx = new AudioCtx();
  if (sfxCtx.state === "suspended") sfxCtx.resume().catch(() => {});
  return sfxCtx;
}

function getNoiseBuffer(ctx) {
  if (sfxNoiseBuf && sfxNoiseBuf.sampleRate === ctx.sampleRate) return sfxNoiseBuf;
  const len = Math.floor(ctx.sampleRate * 1.2);
  const buf = ctx.createBuffer(1, len, ctx.sampleRate);
  const data = buf.getChannelData(0);
  for (let i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
  sfxNoiseBuf = buf;
  return buf;
}

function playSfx(kind) {
  lastSfxAt = performance.now();
  if (musicSilent()) return;
  try {
    const ctx = getSfxCtx();
    if (!ctx) return;
    const now = ctx.currentTime;
    const vol = (volumeSettable ? (musicVolume / VOLUME_STEPS) ** 2 : 0.5) * 0.16;
    if (vol <= 0.001) return;
    const tone = (freq, start, dur, type = "square", gain = vol, endFreq = null) => {
      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = type;
      osc.frequency.setValueAtTime(freq, start);
      if (endFreq) osc.frequency.exponentialRampToValueAtTime(endFreq, start + dur);
      g.gain.setValueAtTime(gain, start);
      g.gain.exponentialRampToValueAtTime(0.0008, start + dur);
      osc.connect(g);
      g.connect(ctx.destination);
      osc.start(start);
      osc.stop(start + dur);
    };
    const noise = (start, dur, filterType, freq, q, gain) => {
      const src = ctx.createBufferSource();
      src.buffer = getNoiseBuffer(ctx);
      const filt = ctx.createBiquadFilter();
      filt.type = filterType;
      filt.frequency.setValueAtTime(freq, start);
      filt.Q.value = q;
      const g = ctx.createGain();
      g.gain.setValueAtTime(gain, start);
      g.gain.exponentialRampToValueAtTime(0.0008, start + dur);
      src.connect(filt);
      filt.connect(g);
      g.connect(ctx.destination);
      src.start(start);
      src.stop(start + dur);
    };
    if (kind === "tick") {
      tone(680, now, 0.045, "square", vol * 0.65);
    } else if (kind === "cardHover") {
      noise(now, 0.035, "bandpass", 2800, 1.8, vol * 0.45);
      tone(920, now, 0.025, "triangle", vol * 0.25);
    } else if (kind === "cardSlam") {
      tone(190, now, 0.14, "triangle", vol * 1.4, 52);
      noise(now, 0.08, "bandpass", 1400, 1.1, vol * 1.15);
      tone(520, now + 0.02, 0.06, "square", vol * 0.55, 240);
    } else if (kind === "open") {
      tone(520, now, 0.04, "triangle", vol * 0.75);
      tone(740, now + 0.035, 0.055, "triangle", vol * 0.75);
    } else if (kind === "pick") {
      tone(780, now, 0.05, "square", vol * 0.85);
      tone(1040, now + 0.04, 0.07, "square", vol * 0.85);
    } else if (kind === "note") {
      tone(660, now, 0.06, "triangle", vol * 0.9);
      tone(880, now + 0.055, 0.09, "triangle", vol * 0.9);
    } else if (kind === "good") {
      tone(523.25, now, 0.08, "square", vol * 0.9);
      tone(659.25, now + 0.07, 0.08, "square", vol * 0.9);
      tone(783.99, now + 0.14, 0.16, "square", vol);
    } else if (kind === "bad") {
      tone(220, now, 0.12, "sawtooth", vol * 1.1, 140);
      tone(155, now + 0.09, 0.2, "sawtooth", vol * 1.1, 95);
    } else if (kind === "discovery") {
      tone(95, now, 0.64, "sine", vol * 1.7, 32);
      noise(now, 0.26, "lowpass", 420, 0.7, vol * 1.2);
      // A minor second and a tritone over the impact.
      for (const freq of [196, 207.65, 277.18]) {
        tone(freq, now + 0.045, 0.62, "square", vol * 0.5);
      }
    }
  } catch (_) {}
}

function stopShatterSfx() {
  for (const node of shatterNodes) {
    try { node.stop(); } catch (_) {}
    try { node.disconnect(); } catch (_) {}
  }
  shatterNodes = [];
}

// Dramatic multi-layered SFX synced to shatter.css:
//   0ms band open -> 260ms first crack -> 380ms fracture -> 520ms explosive glass shatter -> 700ms stamp impact.
function playShatterSfx(agree = false) {
  stopShatterSfx();
  if (musicSilent()) return;
  try {
    const ctx = getSfxCtx();
    if (!ctx) return;
    const t0 = ctx.currentTime;
    const base = (volumeSettable ? (musicVolume / VOLUME_STEPS) ** 2 : 0.5) * 0.34;
    if (base <= 0.001) return;
    const master = ctx.createGain();
    master.gain.value = 1;
    master.connect(ctx.destination);
    shatterNodes.push(master);

    const osc = (type, f0, f1, start, dur, gain) => {
      const o = ctx.createOscillator();
      const g = ctx.createGain();
      o.type = type;
      o.frequency.setValueAtTime(f0, start);
      if (f1 && f1 !== f0) o.frequency.exponentialRampToValueAtTime(f1, start + dur);
      g.gain.setValueAtTime(0.0008, start);
      g.gain.linearRampToValueAtTime(gain, start + Math.min(0.008, dur * 0.2));
      g.gain.exponentialRampToValueAtTime(0.0008, start + dur);
      o.connect(g);
      g.connect(master);
      o.start(start);
      o.stop(start + dur + 0.02);
      shatterNodes.push(o);
    };

    const burst = (start, dur, filterType, f0, f1, q, gain) => {
      const src = ctx.createBufferSource();
      src.buffer = getNoiseBuffer(ctx);
      const filt = ctx.createBiquadFilter();
      filt.type = filterType;
      filt.frequency.setValueAtTime(f0, start);
      if (f1 && f1 !== f0) filt.frequency.exponentialRampToValueAtTime(f1, start + dur);
      filt.Q.value = q;
      const g = ctx.createGain();
      g.gain.setValueAtTime(gain, start);
      g.gain.exponentialRampToValueAtTime(0.0008, start + dur);
      src.connect(filt);
      filt.connect(g);
      g.connect(master);
      src.start(start);
      src.stop(start + dur + 0.02);
      shatterNodes.push(src);
    };

    if (agree) {
      // Resonant crystal ring + triumphant chord for 찬동!
      osc("triangle", 330, 660, t0, 0.22, base * 0.45);
      osc("sine", 1046.5, 1046.5, t0 + 0.26, 0.35, base * 0.65);
      osc("triangle", 1567.98, 1567.98, t0 + 0.26, 0.4, base * 0.45);
      [523.25, 659.25, 783.99, 1046.5, 1318.5].forEach((f, i) => {
        osc("triangle", f, f, t0 + 0.50 + i * 0.04, 0.55, base * 0.45);
      });
      osc("sine", 130.8, 65.4, t0 + 0.68, 0.28, base * 0.9);
      return;
    }

    // 0ms: crisp high shimmer tension into the band (minimal low mud)
    burst(t0, 0.22, "bandpass", 1800, 5200, 2.2, base * 0.28);

    // 260ms: razor-sharp glass fracture ("찌직- 쩍!")
    burst(t0 + 0.26, 0.045, "highpass", 5200, 3200, 1.4, base * 1.15);
    osc("sine", 6200, 4100, t0 + 0.26, 0.045, base * 0.45);
    osc("triangle", 8950, 7400, t0 + 0.265, 0.04, base * 0.35);

    // 380ms: secondary crack splintering across the glass ("쩍-!")
    burst(t0 + 0.38, 0.05, "highpass", 4600, 2800, 1.8, base * 0.95);
    osc("sine", 5400, 3900, t0 + 0.38, 0.05, base * 0.38);
    osc("sine", 7820, 6500, t0 + 0.395, 0.045, base * 0.32);

    // 520ms: bright, piercing glass SHATTER ("쨍그랑—촤르르르!")
    // Tight mid-low snap (never muddy) + blazing highpass glass-burst transient
    osc("triangle", 280, 95, t0 + 0.52, 0.09, base * 0.45);
    burst(t0 + 0.52, 0.14, "highpass", 4200, 2600, 0.9, base * 1.55);
    burst(t0 + 0.54, 0.36, "bandpass", 6800, 3800, 1.1, base * 0.95);

    // Dense inharmonic glass shard shower: initial loud clatter + cascading tiny tinkles on the floor
    // Glass partials use non-integer ratios (~1 : 1.47 : 2.31) so it rings like real shattered glass.
    const shards = [
      // Immediate explosive clatter (520..620ms)
      [0.000, 3850, 0.22, 0.55], [0.008, 5620, 0.18, 0.52], [0.015, 7480, 0.16, 0.48],
      [0.024, 4420, 0.24, 0.50], [0.036, 8920, 0.15, 0.44], [0.048, 6180, 0.21, 0.46],
      [0.062, 3320, 0.25, 0.44], [0.078, 7950, 0.18, 0.42], [0.095, 5140, 0.22, 0.40],
      // Cascading shards bouncing & scattering (630..1080ms)
      [0.120, 9400, 0.13, 0.36], [0.148, 6720, 0.17, 0.35], [0.175, 4880, 0.19, 0.33],
      [0.205, 8350, 0.14, 0.32], [0.238, 10200, 0.11, 0.28], [0.268, 5920, 0.16, 0.28],
      [0.305, 7620, 0.15, 0.25], [0.345, 9150, 0.12, 0.23], [0.388, 6450, 0.14, 0.20],
      [0.435, 8680, 0.11, 0.17], [0.490, 10800, 0.10, 0.14], [0.550, 7200, 0.11, 0.11],
    ];
    for (const [dt, freq, dur, amp] of shards) {
      const start = t0 + 0.52 + dt;
      osc("sine", freq, freq * 0.992, start, dur, base * amp);
      osc("sine", Math.min(13500, freq * 1.47), Math.min(13200, freq * 1.45), start + 0.002, dur * 0.72, base * amp * 0.62);
      if (freq < 5600) {
        osc("triangle", freq * 2.31, freq * 2.28, start + 0.004, dur * 0.45, base * amp * 0.32);
      }
    }

    // 700ms: sharp crystalline slash accent for "논파!" stamp (bright, never dulls the glass tail)
    burst(t0 + 0.70, 0.09, "highpass", 3600, 1800, 1.2, base * 0.75);
    osc("triangle", 1174.66, 1174.66, t0 + 0.70, 0.30, base * 0.34); // D6
    osc("sine", 1760.00, 1760.00, t0 + 0.70, 0.34, base * 0.28);     // A6
    osc("sine", 2349.32, 2349.32, t0 + 0.70, 0.36, base * 0.22);     // D7
  } catch (_) {}
}

// Consistent button SFX across every screen without double-firing when a button already triggered a specific SFX.
if (typeof document !== "undefined") {
  document.addEventListener("click", (ev) => {
    const btn = ev.target?.closest?.("button:not(:disabled)");
    if (!btn || btn.classList.contains("mute-switch")) return;
    if (performance.now() - lastSfxAt < 35) return;
    const kind = btn.matches(".go, .start, .continue, .chapters, .custom, .library-import, .library-play")
      ? "pick"
      : btn.matches(".close, .back, .library-back, #emblem, #log-toggle, #mute")
        ? "open"
        : "tick";
    playSfx(kind);
  });
}
