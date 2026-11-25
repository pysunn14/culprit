// The trial HUD drawn as board-game pieces: the timer, the suspect chips, the round track and the
// prompt card, plus the people helpers every screen shares. All of it is redrawn from /api/state.
const ROUNDS = { what: "사건", alibi: "알리바이", press: "추궁", close_in: "포위", interrogation: "심문", verdict: "지목" };
// Chip colours go to people in a fixed order (the cast, then anyone else a pile belongs to), so a
// person keeps one colour on every screen. Packs carry no colours of their own.
const PERSON_COLORS = ["#4fb3e3", "#e2414b", "#ff7ab0", "#f0b03c", "#a070e0", "#3fc49a", "#e07b39", "#c9e05a", "#9aa7bd"];

const $ = (sel) => document.querySelector(sel);

function esc(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

// A time slot as the timetable and the board beside the talk show it: the name the case gives it large, its clock
// time small beneath. A case that names none of its slots speaks of them by clock time, shown alone: that is the
// case's choice, not a stand-in for a missing name.
function slotHtml(slot) {
  if (!slot.name) return esc(slot.label);
  return `<span class="slot-name">${esc(slot.name)}</span><small class="slot-time">${esc(slot.label)}</small>`;
}

// Everyone the view can name: the cast at the table, and anyone else a card pile belongs to.
function person(id = "") {
  if (!state) return { name: id, portrait: null };
  return state.cast[id] || state.speakers?.[id] || state.piles?.find((p) => p.kind === "person" && p.id === id) ||
    Object.values(state.speakers || {}).find((p) => p.id === id) ||
    { name: id, portrait: null };
}

function personId(id) {
  return state?.speakers?.[id]?.id || id;
}

function personColor(id) {
  const castId = personId(id);
  const inCast = Object.hasOwn(state.cast, castId);
  if (inCast) id = castId;
  const named = !inCast && state.speakers && Object.hasOwn(state.speakers, id) ? state.speakers : state.cast;
  const order = [...new Set([...Object.keys(named), ...(state.piles || []).filter((p) => p.kind === "person").map((p) => p.id)])];
  const i = order.indexOf(id);
  return i < 0 ? "#8e7f84" : PERSON_COLORS[i % PERSON_COLORS.length];
}

// A portrait is cut to a framing: a face token (chips, seats, the cast list), the head and collar of a
// person entry, or the head and shoulders of a role card. Illustrations are bust shots on a square
// canvas with the face in the upper middle; their framing is the part a box shows, [left, top, width]
// as fractions of the picture, and the box's shape gives the height.
const FRAMINGS = {
  face: [0.337, 0.19, 0.327],
  head: [0.27, 0.05, 0.46],
  bust: [0.13, 0.02, 0.74],
};

// Pixel portraits are 64-dot busts (pack.py PIXEL_PORTRAIT_DOTS) with the face centred on column 32,
// from the forehead near row 13 to the chin or the end of a beard near row 39; under a hat the eyes sit
// lower. Their framing is what must stay in view, [top row, rows, columns] around column 32: the box
// draws the dots at the largest whole-pixel size that keeps it in (style.css .framed.pixel), so a box
// shaped otherwise shows more around it but never cuts the face.
const PIXEL_FRAMINGS = {
  face: [12, 28, 28],
  head: [0, 40, 40],
  bust: [0, 48, 60],
};

// A pixel portrait cut to a framing, in a box `size` sets.
function pixelPortrait(p, framing, size) {
  const [top, rows, cols] = PIXEL_FRAMINGS[framing];
  return `<span class="framed pixel" data-framing="${framing}" style="${size}--cy:${top + rows / 2};--rows:${rows};--cols:${cols}">` +
    `<img src="${p.portrait}" alt="" decoding="async"></span>`;
}

// A person's portrait in a box n dots square, or [w, h] dots, cut to a framing. An illustration is not
// AI-made, so it is shown as drawn: scaled smoothly, never turned into dots or blurred. A pixel portrait
// keeps its dots hard. Without a portrait the box is square and holds the first letter of the name.
function portraitBox(p, framing, n) {
  const [w, h] = Array.isArray(n) ? n : [n, n];
  if (!p.portrait) return `<span class="ghost${h >= 24 ? " big" : ""}" style="--n:${h}">${esc(p.name.slice(0, 1))}</span>`;
  if (p.portrait_style === "pixel") return pixelPortrait(p, framing, `--n:${w};--nh:${h};`);
  const [x, y, fw] = FRAMINGS[framing];
  return `<span class="framed" data-framing="${framing}" style="--n:${w};--nh:${h};--fx:${x};--fy:${y};--fw:${fw}">` +
    `<img src="${p.portrait}" alt="" decoding="async"></span>`;
}

// A person's face, n dots square.
function faceToken(id, n) {
  return portraitBox(person(id), "face", n);
}

function preloadPortraits({ cast, piles = [] }) {
  for (const p of [...Object.values(cast), ...piles]) {
    if (p.portrait) sourceImage(p.portrait);
  }
}

// The big portrait beside the cut-in lines: the whole picture, a pixel portrait at whole pixels per dot.
function face(id) {
  const p = person(id);
  if (p.portrait) {
    const img = sourceImage(p.portrait);
    img.alt = p.name;
    img.classList.toggle("pixel", p.portrait_style === "pixel");
    return img;
  }
  const ghost = document.createElement("div");
  ghost.className = "ghost";
  ghost.textContent = p.name.slice(0, 1);
  return ghost;
}

// A viewer's own settings (mute, volume, motion, the portrait switch), kept in this browser's
// localStorage. Storage can be missing or throw (private windows, blocked site data); the setting then
// still works for the session and the failure is logged, so the screen never depends on storage.
function loadValue(key) {
  try {
    return localStorage.getItem(key);
  } catch (e) {
    console.warn(`${key} could not be read`, e);
    return null;
  }
}

function storeValue(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch (e) {
    console.warn(`${key} could not be saved`, e);
  }
}

const loadSwitch = (key) => loadValue(key) === "1";
const storeSwitch = (key, on) => storeValue(key, on ? "1" : "0");

// ---- motion --------------------------------------------------------------------

// Whether the screen plays its motion (dealt and flying cards, the walking piece, the title's clouds
// and lit windows). The OS asks for less motion through prefers-reduced-motion (Windows reports it
// whenever its animation effects are off), and that is the default; the viewer can overrule it in the
// settings panel, and from then on their choice wins over the OS. This is the one place that decides:
// scripts ask reducedMotion(), and stylesheets key their still versions on <html data-motion="reduce">,
// written here, instead of the media query.
const MOTION_KEY = "culprit.motion"; // "full" or "reduce" once the viewer has chosen
const osMotion = matchMedia("(prefers-reduced-motion: reduce)");
let motionChoice = loadValue(MOTION_KEY);

function reducedMotion() {
  if (motionChoice === "full" || motionChoice === "reduce") return motionChoice === "reduce";
  return osMotion.matches;
}

function renderMotion() {
  const reduce = reducedMotion();
  document.documentElement.dataset.motion = reduce ? "reduce" : "full";
  document.querySelectorAll("#settings [data-choice]").forEach((b) => {
    b.setAttribute("aria-pressed", String((b.dataset.choice === "reduce") === reduce));
  });
}

function setMotion(reduce) {
  motionChoice = reduce ? "reduce" : "full";
  storeValue(MOTION_KEY, motionChoice);
  renderMotion();
}

// Motion on or off from wherever the viewer stands (for a keyboard binding).
function toggleMotion() {
  setMotion(!reducedMotion());
}

osMotion.addEventListener("change", renderMotion);
document.querySelectorAll("#settings [data-choice]").forEach((b) => {
  b.onclick = () => setMotion(b.dataset.choice === "reduce");
});
renderMotion();

// ---- settings panel ----------------------------------------------------------------

// The speaker button opens a small panel of the viewer's settings (volume in music.js, motion above).
// While it is open a tap anywhere else only closes it, so closing never also advances the game.
// toggleSettings() with no argument opens or closes it (for a keyboard binding).
function toggleSettings(open = $("#settings").hidden) {
  $("#settings").hidden = !open;
  $("#mute").setAttribute("aria-expanded", String(open));
}

$("#mute").onclick = () => toggleSettings();
// The screen is laid out to fit the phone and has nothing to read up close, so a pinch only throws it out of
// place. Safari ignores the viewport's zoom limits, so its pinch gesture is cancelled here.
document.addEventListener("gesturestart", (ev) => ev.preventDefault());

document.addEventListener("click", (ev) => {
  if ($("#settings").hidden || ev.target.closest("#settings, #mute")) return;
  ev.stopPropagation();
  ev.preventDefault();
  toggleSettings(false);
}, true);

// The viewer can hide the big portrait.
const PORTRAIT_OFF_KEY = "culprit.portraitOff";
let portraitOff = loadSwitch(PORTRAIT_OFF_KEY);

function renderPortraitToggle() {
  const btn = $("#portrait-toggle");
  btn.setAttribute("aria-pressed", String(portraitOff));
  const label = btn.querySelector(".state-text");
  if (label) label.textContent = portraitOff ? "숨김" : "표시";
  $("#stage").classList.toggle("portrait-off", portraitOff);
}

function togglePortrait() {
  portraitOff = !portraitOff;
  storeSwitch(PORTRAIT_OFF_KEY, portraitOff);
  renderPortraitToggle();
}

$("#portrait-toggle").onclick = togglePortrait;
renderPortraitToggle();

let activeSpeaker = null;

function highlightSpeaker(id) {
  activeSpeaker = id && id !== "narrator" ? id : null;
  const castId = activeSpeaker && personId(activeSpeaker);
  document.querySelectorAll("#suspects .chip").forEach((chip) => {
    chip.classList.toggle("speaking", chip.dataset.person === castId);
  });
}

function showPortrait(id, dim = false) {
  const el = $("#portrait");
  el.classList.toggle("dim", dim);
  el.replaceChildren();
  highlightSpeaker(dim ? null : id);
  if (id && id !== "narrator") el.append(face(id));
}

// ---- notebook unread dot (tracks unseen new/updated evidence cards) ----------

const unreadIds = new Set();

function renderUnread() {
  const hasAny = unreadIds.size > 0;
  const badge = $("#emblem .badge");
  if (badge) {
    badge.hidden = !hasAny;
    badge.textContent = "";
  }
  const evTab = $('#dossier nav [data-tab="evidence"]');
  if (evTab) evTab.classList.toggle("has-unread", hasAny);
}

function markUnread(ids) {
  for (const id of ids) if (id) unreadIds.add(id);
  renderUnread();
}

function markEntryRead(id) {
  if (!id || !unreadIds.delete(id)) return;
  renderUnread();
}

function isUnread(id) {
  return unreadIds.has(id);
}

function clearUnread() {
  unreadIds.clear();
  renderUnread();
}

// ---- clock -------------------------------------------------------------------

// The shown time only ever goes down while running: each poll re-syncs with the server,
// and network latency would otherwise make the milliseconds jump back and forth.
let shownMs = Infinity;

function remaining() {
  if (!state) return 0;
  if (state.status !== "running" || state.paused || mode === "start") return state.remaining_ms;
  return Math.max(0, state.remaining_ms - (performance.now() - receivedAt));
}

function fmt(ms) {
  const m = Math.floor(ms / 60000), s = Math.floor(ms / 1000) % 60, x = Math.floor(ms) % 1000;
  return [`${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`, `:${String(x).padStart(3, "0")}`];
}

function renderClock([main, ms]) {
  const big = $("#clock b"), small = $("#clock small");
  if (big.textContent !== main) big.textContent = main;
  if (small.textContent !== ms) small.textContent = ms;
}

function flashPenalty(seconds) {
  const timer = $("#timer");
  const pop = document.createElement("span");
  pop.className = "penalty-pop";
  pop.textContent = `-${seconds}초`;
  timer.append(pop);
  setTimeout(() => pop.remove(), 980);
}

async function showPenaltyFeedback(penaltyMs) {
  const sec = Math.round(penaltyMs / 1000);
  playSfx("bad");
  $("#timer").classList.add("hit");
  $("#stage").classList.add("hit-shake");
  flashPenalty(sec);
  setTimeout(() => {
    $("#timer").classList.remove("hit");
    $("#stage").classList.remove("hit-shake");
  }, 450);
  await splash(`-${sec}초`, "bad", 900);
}

function tick() {
  const timer = $("#timer");
  const tag = timer.querySelector(".state-tag");
  if (state) {
    const isRunning = state.status === "running" && !state.paused && mode !== "start" && mode !== "investigate";
    const estimate = remaining();
    shownMs = isRunning ? Math.min(shownMs, estimate) : estimate;
    renderClock(fmt(shownMs));
    timer.classList.toggle("running", isRunning);
    timer.classList.toggle("paused", !isRunning);
    timer.classList.toggle("low", isRunning && shownMs < 60000);
    if (tag) {
      tag.hidden = isRunning;
      if (!isRunning) tag.textContent = state.status === "investigating" ? "수사" : "정지";
    }
  } else {
    renderClock(["--:--", ":---"]);
    timer.classList.remove("running", "low");
    timer.classList.add("paused");
    if (tag) tag.hidden = true;
  }
  requestAnimationFrame(tick);
}

// ---- chips, track, prompt card -----------------------------------------------

// Polled every second: a piece is redrawn only when it changes, so the faces never blink.
function setHtml(el, html) {
  if (el.dataset.html !== html) {
    el.dataset.html = html;
    el.innerHTML = html;
    return true;
  }
  return false;
}

let lastSuspects = null;

function renderTrack() {
  if (!state) return;
  const preTrial = state.status !== "running";
  $("#stage").classList.toggle("pre-trial", preTrial);
  let labels, at;
  if (state.format === "story") {
    labels = Array.from({ length: state.debate_count || 0 }, (_, i) => `${i + 1}라운드`);
    at = preTrial ? -1 : state.debate_index;
  } else {
    const phases = state.phases || Object.keys(ROUNDS);
    labels = phases.map((phase) => ROUNDS[phase]);
    at = state.beat ? phases.indexOf(state.beat.phase) : -1;
  }
  setHtml($("#track"), labels.map((label, i) => i === at
    ? `<span class="on" title="${label} (${i + 1}/${labels.length})">${sprite("pawn")}<b>${label}</b></span>`
    : `<span class="${i < at ? "past" : ""}" title="${label}"><b>${i + 1}</b></span>`).join(""));

  const suspectsBox = $("#suspects");
  if (preTrial) {
    lastSuspects = null;
    setHtml(suspectsBox, "");
    layoutHud();
    return;
  }
  const current = state.suspects || [];
  const cleared = lastSuspects ? lastSuspects.filter((id) => !current.includes(id)) : [];
  const chipsHtml = current.map((id) =>
    `<button type="button" class="px chip" data-person="${id}" style="--c:${personColor(id)}" title="${esc(person(id).name)} (프로필 보기)">${faceToken(id, 18)}</button>`).join("");
  if (setHtml(suspectsBox, chipsHtml)) {
    suspectsBox.querySelectorAll("button.chip").forEach((btn) => {
      btn.onclick = () => {
        playSfx("open");
        openPersonProfile(btn.dataset.person);
      };
    });
    if (cleared.length && !reducedMotion()) {
      cleared.forEach((id) => {
        const ghost = document.createElement("button");
        ghost.type = "button";
        ghost.className = "px chip cleared";
        ghost.style.setProperty("--c", personColor(id));
        ghost.innerHTML = faceToken(id, 18);
        suspectsBox.append(ghost);
        setTimeout(() => ghost.remove(), 680);
      });
    }
  }
  lastSuspects = [...current];
  highlightSpeaker(activeSpeaker);
  layoutHud();
}

// The prompt card says what the beat asks of the player. It names no question: the player tells what is argued
// from what is said (docs/question-chain-design.md "화면").
function showBanner(beat) {
  $("#banner").textContent = beat.prompt || "";
  $("#banner").hidden = !beat.prompt;
  layoutHud();
}

// Screens laid under the HUD (choices, rebuttals held upright) start below its lowest piece in the
// top half of the screen, which moves with the number of chips.
function layoutHud() {
  const stage = $("#stage").getBoundingClientRect();
  $("#stage").style.setProperty("--timer-w", `${$("#timer").offsetWidth}px`);
  // Held sideways the prompt card shares the top row with the chips, so it may grow up to them. Where its line
  // is longer than that room ("반론하거나 찬동하라" on a phone), it takes a row of its own under the buttons.
  const banner = $("#banner");
  banner.classList.remove("low");
  banner.style.maxWidth = "";
  if (matchMedia("(orientation: landscape)").matches) {
    const room = Math.floor($("#suspects").getBoundingClientRect().left - banner.getBoundingClientRect().left - 12);
    if (banner.offsetWidth > room) banner.classList.add("low");
    else banner.style.maxWidth = `${room}px`;
  }
  const pieces = ["#emblem", "#timer", "#suspects", "#track", "#banner"];
  if (state?.format === "story") pieces.push("#mute", "#log-toggle");
  const bottoms = pieces.map((s) => $(s))
    .filter((el) => el.offsetParent !== null && getComputedStyle(el).visibility !== "hidden")
    .map((el) => el.getBoundingClientRect())
    .filter((r) => r.top - stage.top < stage.height / 2)
    .map((r) => r.bottom - stage.top);
  $("#stage").style.setProperty("--hud-bottom", `${Math.ceil(Math.max(0, ...bottoms))}px`);
}

const hudWatch = new ResizeObserver(() => layoutHud());
hudWatch.observe($("#banner"));
hudWatch.observe($("#timer"));
addEventListener("resize", layoutHud);
