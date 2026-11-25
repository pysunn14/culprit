// The lines the cast say between the screens that take a pick: the opening talk of the trial, the
// interlude between rounds, the hypotheses before a choice, a beat's bridge, the lines after an answer,
// and the talk over the cards a pile turns up (opening.js dealOverTable). They are all said in the dialogue
// box (#dialogue); the leaning cut-in text (#panel) is the debate's own (debate.js).
// Each line waits for a tap (or Enter, Space, Z through keys.js, which clicks the same box), or with AUTO
// on for its reading time (auto.js); the skip button passes over the rest (skip.js). A line is
// { speaker, text }, and two kinds of line are drawn apart from plain talk:
//
// - A thought (`inner: true`): someone at the table, as a rule the player, thinking and not saying.
//   It has no name tag, stands in brackets in a dimmer colour, and the portrait is dimmed, so it plainly
//   was not heard at the table.
// - A relay: people taking one short word each in quick turns ("하얀……!", "페인트……!"). The words
//   gather on one screen, the next speaker taking over by themselves after a beat, with the name tag
//   and the portrait passing along; a tap shows the rest at once, and the screen then waits like any
//   line. A line that carries `relay` is in a relay exactly when it is true. Without the field
//   a relay is told by its look: two or more lines in a row by different people, each a few letters
//   ending in "!" or "…", which no other line of the narration looks like. The server sends either field
//   only when it is true, and has the writer mark exactly the lines that look so (culprit/line.py).
const TYPE_MS = 32; // the dialogue box types a line out at this pace
const RELAY_MAX_LETTERS = 8; // punctuation and spaces aside
const RELAY_STEP_MS = 420;

const isInner = (line) => line.inner === true;

function innerText(text) {
  return /^[(（]/.test(text) ? text : `(${text})`;
}

// ---- bold words ----------------------------------------------------------------------

// The narration marks the few words a line is about as **word** (docs/engine-contract.md), in lines and
// in a statement's segments alike, and the view draws them bold wherever a line is put up: the dialogue
// box, the debate's cut-in text, the quoted statement over the chips, a card's note and the talk log. A
// marker without its pair is left as written, so a slip in the narration shows instead of vanishing.
const BOLD = /\*\*(.+?)\*\*/g;

// The text as it reads, markers taken out (for reading time, length and the relay's look).
function plainText(text) {
  return text.replace(BOLD, "$1");
}

// The text as nodes, its marked words in <strong> (drawn a font dot thicker, style.css), cut to its first
// `limit` letters as read, which is how the dialogue box types a line out.
function richNodes(text, limit = Infinity) {
  const nodes = [];
  let at = 0;
  let left = limit;
  const add = (part, bold) => {
    if (left <= 0 || !part) return;
    const shown = part.slice(0, left);
    left -= shown.length;
    if (!bold) return nodes.push(document.createTextNode(shown));
    const b = document.createElement("strong");
    b.textContent = shown;
    nodes.push(b);
  };
  for (const m of text.matchAll(BOLD)) {
    add(text.slice(at, m.index), false);
    add(m[1], true);
    at = m.index + m[0].length;
  }
  add(text.slice(at), false);
  return nodes;
}

// The same as HTML, for markup built as a string (cards.js).
function richHtml(text) {
  return esc(text).replace(BOLD, "<strong>$1</strong>");
}

function relayWord(line) {
  if ("relay" in line) return line.relay === true;
  if (isInner(line) || line.speaker === "narrator") return false;
  const text = plainText(line.text).trim();
  return text.replace(/[\s\p{P}]/gu, "").length <= RELAY_MAX_LETTERS && /(?:[!…]|\.\.\.)$/.test(text);
}

// The lines in the runs they are shown in: a relay is one run, every other line a run of its own.
function runsOf(lines) {
  const runs = [];
  for (const line of lines) {
    const run = runs[runs.length - 1];
    const last = run && run[run.length - 1];
    if (last && relayWord(last) && relayWord(line) && last.speaker !== line.speaker) run.push(line);
    else runs.push([line]);
  }
  return runs;
}

// The stage is cleared for talk even when the talk is being skipped (skip.js), so what follows finds it
// as it would after watching. Every line goes into the talk log (log.js) as it is shown, or as skipped
// when the skip passes over it. A line shown puts up what it brings up beside the box (aid.js), which
// stays while the talk stays on it and goes with the talk.
async function playLines(lines, { relay = true, present, holdLast = false } = {}) {
  if (!lines || !lines.length) return;
  clearStage();
  await inTalk(async () => {
    for (const run of relay ? runsOf(lines) : lines.map((line) => [line])) {
      if (skipping) logSkipped(run);
      else await (run.length > 1 ? showRelay(run) : showLine(run[0], present));
    }
  });
  if (!holdLast || skipping) $("#dialogue").hidden = true;
  await endAid();
}

// Resolves on a tap on `el` once the tap that put it up is past, or on a skip. `more` is asked first on
// every tap, however soon it comes: while it has more to show (the rest of a line being typed, the rest of a
// relay), the tap shows it whole at once. Only moving on waits out the tail of the tap that put the line up.
// `whole` resolves once all of it is up; from then on AUTO (auto.js) moves on by itself after a short while.
function tapped(el, more, whole) {
  const shownAt = performance.now();
  return untilSkipped((done) => {
    const onTap = () => {
      if (more() || performance.now() - shownAt < TAP_GUARD_MS) return;
      done();
    };
    let over = false;
    let stopAuto = () => {};
    whole.then(() => { if (!over) stopAuto = autoMoveOn(done); });
    el.addEventListener("click", onTap);
    return () => {
      over = true;
      el.removeEventListener("click", onTap);
      stopAuto();
    };
  });
}

// The name tag, and beside it the speaker's face, which only shows where the big portrait cannot stand
// (opening.css). Neither shows for the narrator or a thought.
function nameInBox(id) {
  const name = $("#dialogue .name");
  const face = $("#dialogue .face");
  name.hidden = face.hidden = !id || id === "narrator";
  if (name.hidden) return;
  name.textContent = person(id).name;
  name.style.setProperty("--c", personColor(id));
  face.innerHTML = faceToken(id, 16);
  face.style.setProperty("--c", personColor(id));
}

async function showLine(line, present) {
  const box = $("#dialogue");
  const text = $("#dialogue .text");
  const inner = isInner(line);
  nameInBox(inner ? null : line.speaker);
  box.classList.toggle("inner", inner);
  if (present) {
    await present(line);
    if (skipping) return logSkipped([line]);
  } else {
    showPortrait(line.speaker, inner || line.speaker === "narrator");
  }
  box.hidden = false;
  sayAid(line);
  const full = inner ? innerText(line.text) : line.text;
  const length = plainText(full).length;
  logLine(line);
  let shown = 0;
  let typed;
  const whole = new Promise((resolve) => { typed = resolve; });
  text.replaceChildren();
  const timer = setInterval(() => {
    shown += 1;
    text.replaceChildren(...richNodes(full, shown));
    if (shown < length) return;
    clearInterval(timer);
    typed();
  }, TYPE_MS);
  await tapped(box, () => {
    if (shown >= length) return false;
    clearInterval(timer);
    shown = length;
    text.replaceChildren(...richNodes(full));
    typed();
    return true;
  }, whole);
  clearInterval(timer); // a skip leaves the line half typed
}

// ---- a line held under a pick ----------------------------------------------------------------
// A quiz is the player breaking off mid-sentence (chain.js showQuiz), and that line stays in the dialogue
// box while the words that finish it are picked: no arrow asks for a tap, and a tap does nothing. It is typed
// out and logged the first time it is put up (`once`), and shown whole when it comes back with nothing new
// said (back from the debate's questions, or after a reload). The words not typed yet are laid out unseen, so
// the box has its full height from the first letter and what stands over it never moves.
let heldTimer = null;

function holdLine(line, once) {
  const box = $("#dialogue");
  const text = $("#dialogue .text");
  const full = line.text;
  const plain = plainText(full);
  clearInterval(heldTimer);
  nameInBox(line.speaker);
  box.classList.remove("inner");
  box.classList.add("held");
  showPortrait(line.speaker);
  const show = (shown) => {
    const rest = document.createElement("span");
    rest.className = "untyped";
    rest.textContent = plain.slice(shown);
    text.replaceChildren(...richNodes(full, shown), rest);
  };
  box.hidden = false;
  if (!logLine(line, { once })) return show(plain.length);
  let shown = 0;
  show(0);
  heldTimer = setInterval(() => {
    shown += 1;
    show(shown);
    if (shown >= plain.length) clearInterval(heldTimer);
  }, TYPE_MS);
}

function releaseLine() {
  clearInterval(heldTimer);
  const box = $("#dialogue");
  if (!box.classList.contains("held")) return;
  box.classList.remove("held");
  box.hidden = true;
}

// A relay on one screen: each word joins the ones before it, which dim, and the name tag and the
// portrait go to whoever has just spoken. Without motion every word is there at once.
async function showRelay(run) {
  const box = $("#dialogue");
  const text = $("#dialogue .text");
  box.classList.remove("inner");
  text.replaceChildren();
  box.hidden = false;
  let said = 0;
  let timer = null;
  let allSaid;
  const whole = new Promise((resolve) => { allSaid = resolve; });
  const say = (line) => {
    text.querySelectorAll(".relay").forEach((w) => w.classList.add("past"));
    const word = document.createElement("span");
    word.className = "relay";
    word.replaceChildren(...richNodes(line.text));
    if (text.childNodes.length) text.append(" ");
    text.append(word);
    nameInBox(line.speaker);
    showPortrait(line.speaker);
    sayAid(line);
    logLine(line);
  };
  const sayAll = () => { clearTimeout(timer); while (said < run.length) say(run[said++]); allSaid(); };
  const step = () => {
    say(run[said++]);
    if (said < run.length) timer = setTimeout(step, RELAY_STEP_MS);
    else allSaid();
  };
  if (reducedMotion()) sayAll();
  else step();
  await tapped(box, () => {
    if (said >= run.length) return false;
    sayAll();
    return true;
  }, whole);
  clearTimeout(timer); // a skip leaves the relay half said
  logSkipped(run.slice(said));
}
