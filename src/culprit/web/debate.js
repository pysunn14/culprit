// Debate: the statements cycle on their own, a tap or "다음" moves on, and pointing at a pink word
// challenges it: the rebuttal chain (chain.js) holds the statement and opens the player's picks. A
// word with only a question on it (ask.js) is drawn apart from the pink ones and opens its question.
// Each lap of the statements ends with the player's hint, when the debate has hints, and the next
// lap opens with the splash the debate opened with (app.js enterBeat), as in the game this one follows.
let stmtIndex = 0;
let cycleCount = 0;
let onLoopLine = false;
let reactIndex = -1; // -1: the statement itself; 0..n: its reactions
let stepTimer = null;
let stepMs = 0;
let stepAdvance = null;
let cutSwap = null;
let cycleHeld = false;
let paceAnim = null;

function stopPaceBar() {
  if (paceAnim) { paceAnim.cancel(); paceAnim = null; }
  const bar = $("#pace-bar");
  if (bar) { bar.hidden = true; bar.classList.remove("paused"); }
}

function pausePaceBar() {
  const bar = $("#pace-bar");
  if (!bar) return;
  if (paceAnim) paceAnim.pause();
  bar.classList.add("paused");
}

function startPaceBar(ms) {
  const bar = $("#pace-bar");
  if (!bar) return;
  const fill = bar.querySelector("i");
  if (paceAnim) { paceAnim.cancel(); paceAnim = null; }
  bar.hidden = false;
  bar.classList.remove("paused");
  fill.style.transform = "scaleX(1)";
  paceAnim = fill.animate([{ transform: "scaleX(1)" }, { transform: "scaleX(0)" }], { duration: ms, easing: "linear", fill: "forwards" });
  if (logOpen()) pausePaceBar();
}

function stopCycle() { clearTimeout(stepTimer); stepTimer = null; cycleHeld = false; stopPaceBar(); }

// The talk log (log.js) lies over the debate while it is open: a running cycle waits under it and goes on
// once it closes, so the player comes back to the line they left. Anything that stops the cycle meanwhile
// ends the wait.
function holdCycle() {
  if (!stepTimer) return;
  clearTimeout(stepTimer);
  stepTimer = null;
  cycleHeld = true;
  pausePaceBar();
}

function releaseCycle() {
  if (!cycleHeld) return;
  cycleHeld = false;
  schedule(stepMs, stepAdvance);
}

// A line put up while the log is open (it was opened over a splash) waits under it as a line already up does.
function schedule(ms, onAdvance = advance) {
  clearTimeout(stepTimer);
  stepTimer = null;
  cycleHeld = false;
  stepMs = ms;
  stepAdvance = onAdvance;
  startPaceBar(ms);
  if (logOpen()) cycleHeld = true;
  else stepTimer = setTimeout(onAdvance, ms);
}

const DEBATE_PACE = 1;

function readMs(text, base, perChar, min, max) {
  return DEBATE_PACE * Math.min(max, Math.max(min, base + perChar * text.length));
}

function advance() {
  if (state?.format === "story") return storyPanelTap?.();
  if (mode !== "trial" || !state.beat || state.beat.type !== "debate") return;
  const statements = state.beat.statements;
  if (onLoopLine) return startLap();
  const reactions = statements[stmtIndex].reactions || [];
  if (reactIndex + 1 < reactions.length) { reactIndex += 1; return showReaction(reactions[reactIndex]); }
  if (stmtIndex >= statements.length - 1) return showLoopLine();
  stmtIndex += 1;
  showStatement();
}

// ---- cut-in text -------------------------------------------------------------

// Every line said while the debate runs (its statements, the reactions after them, the hints between
// rounds of them) is cut-in text in the panel, which leans as a whole (hud.css #statement). Each goes
// into the talk log (log.js) the first time it is shown; the cycle shows them again and again.

function setSpeaker(id) {
  const el = $("#speaker");
  el.textContent = person(id).name;
  el.style.setProperty("--c", personColor(id));
  el.hidden = false;
}

function swapPanel(render) {
  const panel = $("#panel");
  panel.hidden = false;
  const el = $("#statement");
  el.classList.add("fade");
  clearTimeout(cutSwap);
  cutSwap = setTimeout(() => {
    panel.classList.remove("inner");
    render(el);
    fitCut();
    if (document.fonts.status !== "loaded") document.fonts.ready.then(fitCut);
    el.classList.remove("fade");
  }, 90);
}

// A line too long for the panel is set smaller, a step at a time (hud.css #statement --cut-fit), until it
// fits: all of its turned box (the box's bounding rect takes the turn in) on the screen, below the panel's
// top and above the pager, nothing cut off by the box's own edge (held upright the box may not grow past
// the panel's height), and the pager still inside the panel. A line that fits at no size stays at the
// smallest and is reported. Measured in the dot font, and again when the screen changes size.
function cutFits(el) {
  const box = el.getBoundingClientRect();
  const panel = $("#panel").getBoundingClientRect();
  const pager = $("#pager").getBoundingClientRect();
  const pace = $("#pace-bar");
  const footTop = Math.min(pager.top, pace && !pace.hidden ? pace.getBoundingClientRect().top : Infinity);
  return el.scrollHeight <= el.clientHeight && box.left >= 0 && box.right <= innerWidth
    && box.top >= panel.top && box.bottom <= footTop && pager.bottom <= panel.bottom;
}

function fitCut() {
  if ($("#panel").hidden) return;
  const el = $("#statement");
  let fit = 0;
  el.style.setProperty("--cut-fit", fit);
  while (!cutFits(el)) {
    const size = getComputedStyle(el).fontSize;
    el.style.setProperty("--cut-fit", fit + 1);
    if (getComputedStyle(el).fontSize === size) { // already at the smallest size
      el.style.setProperty("--cut-fit", fit);
      console.warn(`the cut-in line does not fit its panel even at ${size}`, el.textContent);
      return;
    }
    fit += 1;
  }
}
addEventListener("resize", fitCut);

// A thought (talk.js) keeps the tag's room but not its name, so the line stays where lines stand.
function sayLine(line) {
  const inner = isInner(line);
  swapPanel((el) => {
    setSpeaker(line.speaker);
    $("#panel").classList.toggle("inner", inner);
    showPortrait(line.speaker, inner);
    el.replaceChildren(...richNodes(inner ? innerText(line.text) : line.text));
  });
}

// `held` names the word being challenged (its fact) or asked about (its question): the statement then
// stays put (holdStatement).
function showStatement(held = null) {
  onLoopLine = false;
  reactIndex = -1;
  const s = state.beat.statements[stmtIndex];
  logLine(s, { once: `${state.beat.id}/${s.id}` });
  drawStatement(s, (seg) => seg.fact ? pickWord(s, seg) : openWordQuestion(s, seg), held);
  if (held) return $("#pager").replaceChildren();
  renderPager();
  const text = plainText(s.segments.map((seg) => seg.text).join(""));
  schedule(readMs(text, 3000, 150, 6000, 12000));
}

function drawStatement(s, onWord, held = null) {
  swapPanel((el) => {
    setSpeaker(s.speaker);
    showPortrait(held ? playerId() : s.speaker);
    el.replaceChildren(...s.segments.flatMap((seg) => {
      if (!seg.fact && !seg.inquiry) return richNodes(seg.text);
      const word = document.createElement("span");
      if (seg.fact) {
        word.className = seg.fact === held ? "kw picked" : "kw";
        word.dataset.fact = seg.fact;
      } else {
        word.className = `qw${seg.inquiry === held ? " picked" : ""}${wasAsked(seg.inquiry) ? " asked" : ""}`;
        word.dataset.inquiry = seg.inquiry;
      }
      word.replaceChildren(...richNodes(seg.text));
      word.onclick = (ev) => {
        ev.stopPropagation();
        playSfx("pick");
        onWord(seg);
      };
      return [word];
    }));
  });
}

// Someone chimes in after a statement: free talk with no keywords to point at.
function showReaction(line) {
  logLine(line, { once: `${state.beat.id}/${state.beat.statements[stmtIndex].id}/${reactIndex}` });
  sayLine(line);
  renderPager();
  schedule(readMs(plainText(line.text), 2200, 110, 3500, 8000));
}

function showLoopLine() {
  const lines = state.beat.loop_lines || [];
  if (!lines.length) return startLap();
  const at = Math.min(cycleCount, lines.length - 1); // hints escalate, then stay at the strongest
  const line = lines[at];
  logLine(line, { once: `${state.beat.id}/hint/${at}` });
  cycleCount += 1;
  onLoopLine = true;
  sayLine(line);
  renderPager();
  schedule(readMs(plainText(line.text), 2500, 120, 5000, 9000));
}

// The splash comes up over the stage with the panel put away, so nothing can be pointed at while it shows,
// and the clock is held for it as for the splash before the debate. The statements then run from the first.
async function startLap() {
  stopCycle();
  onLoopLine = false;
  mode = "scene";
  $("#panel").hidden = true;
  await pauseClock();
  await splash(BEAT_SPLASH.debate);
  if (state.status !== "running") return finish();
  await resumeClock();
  mode = "trial";
  stmtIndex = 0;
  showStatement();
}

// Statements a question has just opened (ask.js developDebate) squeeze into the row of dots, once: the next
// time the row is drawn their dots open a gap among the others and flash in.
const squeezing = new Set();

function squeezeIn(ids) {
  ids.forEach((id) => squeezing.add(id));
}

function renderPager(statements = state.beat.statements, {
  active = onLoopLine ? -1 : stmtIndex,
  select = (i) => { stmtIndex = i; showStatement(); },
  next = advance,
} = {}) {
  const dots = statements.map((s, i) => {
    const hasKw = s.segments.some((g) => g.fact);
    const hasUnasked = s.segments.some((g) => g.inquiry && !wasAsked(g.inquiry));
    const dot = document.createElement("button");
    dot.className = `pg${i === active ? " on" : ""}${hasKw ? " has-kw" : ""}${hasUnasked ? " has-ask" : ""}${squeezing.delete(s.id) ? " new" : ""}`;
    dot.setAttribute("aria-label", `${i + 1}`);
    dot.title = `${person(s.speaker).name}의 발언 ${i + 1}${hasUnasked ? " (미확인 질문 있음)" : ""}`;
    dot.onclick = (ev) => { ev.stopPropagation(); playSfx("tick"); select(i); };
    return dot;
  });
  const button = document.createElement("button");
  button.className = "px next";
  button.innerHTML = `<span>다음</span>${sprite("right")}`;
  button.onclick = (ev) => { ev.stopPropagation(); playSfx("tick"); next(); };
  $("#pager").replaceChildren(...dots, button);
}

// ---- the challenged word ---------------------------------------------------------

// Pointing at a pink word challenges it: the engine opens the word's rebuttal chain at its retort, which
// chain.js draws once the answer is in.
function playerId() {
  return state.player.id;
}

function pickWord(statement, seg) {
  stopCycle();
  submit({ type: "keyword", beat: state.beat.id, statement: statement.id, fact: seg.fact });
}

// The statement stays in its panel, not cycling, with the word picked lit (a pink word by its fact, a
// question word by its question) and the player on stage. It is drawn again only when something else
// is in the panel.
function holdStatement(statement, seg) {
  const at = state.beat.statements.findIndex((s) => s.id === statement.id); // the state is replaced on every poll
  const inView = !$("#panel").hidden && at === stmtIndex && reactIndex === -1 && !onLoopLine;
  stmtIndex = at;
  const held = seg.fact || seg.inquiry;
  if (!inView) return showStatement(held);
  holdRenderedStatement(held);
}

function holdRenderedStatement(held) {
  document.querySelectorAll("#statement .kw, #statement .qw").forEach((word) =>
    word.classList.toggle("picked", (word.dataset.fact || word.dataset.inquiry) === held));
  $("#pager").replaceChildren();
  showPortrait(playerId());
}

// The debate goes on from this statement, as from one a question has just opened (ask.js).
function goOnFrom(id) {
  const at = state.beat.statements.findIndex((s) => s.id === id);
  if (at < 0) throw new Error(`statement ${id} is not on the table`);
  stmtIndex = at;
}

function resumeDebate() {
  if (mode === "trial" && state.beat && state.beat.type === "debate") schedule(stepMs || DEBATE_PACE * 6000);
}

// Back from a word (its retorts left, its question not asked): the statement it is in is drawn again with
// the pager under it, and the debate cycles on from there.
function backToDebate() {
  if (mode === "trial" && state.beat && state.beat.type === "debate") showStatement();
}
