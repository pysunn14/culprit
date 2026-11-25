// The talk log: every line the screen has put up this game, in the order it came, to scroll back
// through. It is the view's own record, never sent to the engine. The places that put lines up hand
// them here as they do: the dialogue box (talk.js playLines, showLine, showRelay) and the debate's cut-in
// panel (debate.js showStatement, showReaction, showLoopLine). Lines the skip (skip.js) passes over are
// handed over too, marked as skipped, by whatever would have shown them (talk.js playLines and
// showRelay, opening.js playOpening, dealOverTable and drawEntries), and drawn dim.
//
// Beside lines the log keeps what the player asked (ask.js logAsk), the question's label put before its
// answer, and the role cards' notes turned up at the end (opening.js revealRoles), each under its writer.
//
// The debate cycles through its statements, reactions and hints, so each of those is kept the first time
// it is shown only (`once`). A divider names each scene (the table, the investigation, the trial, a beat
// by its kind, the close); app.js says which scene the lines are in, and the divider is
// written with the scene's first line, so a scene with no lines leaves none.
//
// The log is kept for the game in this tab's sessionStorage, so a reload keeps it. The server names no
// game, so a game is told by the view itself: starting one (app.js beginTrial, the only path that resets
// the engine) clears the log, and on load a kept log is dropped when it belongs to another case or the
// engine has been reset since it was written (state.version, the engine's event count, only grows within
// a game; a reset made before the engine counted anything cannot be told). Storage can be missing or
// throw; the log then lives only in the page, and the failure is logged.
//
// It opens over every screen but the title (the button and L, keys.js), and while open it takes every
// tap and key but the settings row above it; the clock runs on as it does under the notebook. The
// debate's statements wait under it (debate.js holdCycle), and so does a line AUTO would move on
// (auto.js armAuto), so closing it finds the screen as it was left.
const LOG_KEY = "culprit.talkLog";
const BEAT_KIND = { debate: "토론", choice: "추리", evidence: "증거 제시", person: "인물 지목", reconstruct: "사건 재구성",
  accuse: "범인 지목" };

const newBook = () => ({ game: state.title, version: 0, scene: null, said: [], entries: [] });
let book = null; // set on load (resumeLog), once the state is in
let scene = null; // { key, label } of the scene lines are said in now

function loadBook() {
  try {
    const raw = sessionStorage.getItem(LOG_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (e) {
    console.warn("the talk log could not be read", e);
    return null;
  }
}

function saveBook() {
  try {
    sessionStorage.setItem(LOG_KEY, JSON.stringify(book));
  } catch (e) {
    console.warn("the talk log could not be saved", e);
  }
}

// On load: the kept log, when it is of the game the engine is playing.
function resumeLog() {
  const kept = loadBook();
  book = kept && kept.game === state.title && kept.version <= state.version ? kept : newBook();
}

// A new game.
function startLog() {
  book = newBook();
  scene = null;
  saveBook();
}

function logScene(key, label) {
  scene = { key, label };
}

function logBeat(beat) {
  logScene(`beat:${beat.id}`, BEAT_KIND[beat.type]);
}

function write(entry) {
  if (scene && scene.key !== book.scene) {
    book.scene = scene.key;
    book.entries.push({ scene: scene.label });
    showEntry(book.entries[book.entries.length - 1]);
  }
  book.entries.push(entry);
  book.version = state.version;
  saveBook();
  showEntry(entry);
}

// A line as the server sends it: { speaker, text, inner }, or a statement's { speaker, segments }, whose
// words with a fact are its red words. `once` keeps it to its first showing. True when it was written.
function logLine(line, { skipped = false, once = null } = {}) {
  if (once) {
    if (book.said.includes(once)) return false;
    book.said.push(once);
  }
  const entry = { who: line.speaker };
  if (line.segments) entry.words = line.segments.map((seg) => [seg.text, !!seg.fact]);
  else entry.text = line.text;
  if (isInner(line)) entry.inner = true;
  if (skipped) entry.skipped = true;
  write(entry);
  return true;
}

function logSkipped(lines) {
  for (const line of lines) logLine(line, { skipped: true });
}

function logAsk(label) {
  write({ ask: label });
}

function logMemo(person, lines) {
  write({ who: person, memo: lines.map((line) => line.text) });
}

// ---- the list ----------------------------------------------------------------------

function entryEl(entry) {
  const el = document.createElement(entry.scene ? "div" : "p");
  if (entry.scene) {
    el.className = "sec";
    el.textContent = entry.scene;
    return el;
  }
  if (entry.ask) {
    el.className = "line ask";
    el.innerHTML = sprite("ask");
    el.append(entry.ask);
    return el;
  }
  el.className = `line${entry.words ? " stmt" : ""}${entry.memo ? " memo" : ""}${entry.inner ? " inner" : ""}${entry.skipped ? " skipped" : ""}`;
  if (entry.who && entry.who !== "narrator") {
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = person(entry.who).name;
    el.style.setProperty("--c", personColor(entry.who));
    el.append(who);
  }
  if (entry.words) {
    el.append(...entry.words.flatMap(([text, kw]) => {
      if (!kw) return richNodes(text);
      const word = document.createElement("span");
      word.className = "kw";
      word.replaceChildren(...richNodes(text));
      return [word];
    }));
  } else if (entry.memo) {
    el.append(...entry.memo.map((text) => {
      const line = document.createElement("span");
      line.className = "row";
      line.replaceChildren(...richNodes(text));
      return line;
    }));
  } else el.append(...richNodes(entry.inner ? innerText(entry.text) : entry.text));
  return el;
}

const logList = () => $("#log .list");

function logOpen() {
  return !$("#log").hidden;
}

// A line said while the log is open (a relay's next word) joins the list, which stays at its foot if it
// was there.
function showEntry(entry) {
  if (!logOpen()) return;
  const list = logList();
  const atFoot = list.scrollTop + list.clientHeight >= list.scrollHeight - 2;
  list.append(entryEl(entry));
  if (atFoot) list.scrollTop = list.scrollHeight;
}

function openLog() {
  const list = logList();
  list.replaceChildren(...book.entries.map(entryEl));
  $("#log").hidden = false;
  $("#log-toggle").setAttribute("aria-expanded", "true");
  list.scrollTop = list.scrollHeight;
  holdCycle();
  armAuto();
}

function closeLog() {
  $("#log").hidden = true;
  $("#log-toggle").setAttribute("aria-expanded", "false");
  releaseCycle();
  armAuto();
}

// Arrows scroll a couple of lines, Page Up and Page Down nearly a screen (keys.js).
function scrollLog(how) {
  const list = logList();
  const line = parseFloat(getComputedStyle(list).lineHeight) * 2;
  const page = list.clientHeight * 0.9;
  list.scrollBy({ top: { up: -line, down: line, pageUp: -page, pageDown: page }[how] });
}

$("#log-toggle").onclick = () => (logOpen() ? closeLog() : openLog());
$("#log .close").onclick = closeLog;
