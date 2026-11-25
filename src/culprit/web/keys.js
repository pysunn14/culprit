// Keyboard play for a computer, kept in one place: which screen is in front, what can be picked on it,
// and what moves it on. Keys only point at and press what a tap would (element.click()), so every rule
// stays in the screens' own handlers and the engine; this file adds no path a mouse or a finger lacks.
//
//   Enter, Space, Z    press what the cursor points at, or move the story on (dialogue, cards, statements)
//   arrows             move the cursor to the nearest thing that way; Tab and Shift+Tab go in order. In a
//                      list turned in pages, going past a page's edge turns to the next page that way;
//                      on a screen with nothing to point at, left and right turn its pages
//   1 to 9             pick the n-th option, chip of a rebuttal chain or word of a statement (pink or with
//                      a question) at once
//   Esc, X             close what is open on top (a word's retorts or question, the list of a debate's
//                      questions, the confirm bubble, a profile or a card open on its own, the notebook);
//                      past a chain's retort the step itself has nothing to close, as there is no way out
//   S                  skip the talk under way, up to where the player next picks (skip.js)
//   A                  turn AUTO on or off, while its button is up: the talk then moves on by itself (auto.js)
//   D                  open or close the notebook; M mutes; - and + turn the music down and up; P hides the big portrait
//   L                  open or close the talk log (log.js). While it is open, up and down scroll it, Page Up
//                      and Page Down scroll it a screen, Esc and X close it too, and no other key reaches
//                      the screen under it but the settings row's (M, - and +, P)
//
// The cursor is a gold dot arrow (#cursor) beside what it points at, plus that thing's own hover look
// (.kb). It shows once a key is used, and while the mouse rests on something pickable it follows the
// mouse instead. Touch input never shows it, so play on a phone is untouched.

const all = (sel) => [...document.querySelectorAll(sel)].filter(shown);

function shown(el) {
  return !!el && !el.hidden && !el.disabled && el.offsetParent !== null && getComputedStyle(el).visibility !== "hidden";
}

// The screens that take keys, frontmost first (their z-index order in the CSS); the first one shown is
// the one in front. `items` are what the cursor can point at, `next` what moves the story on when the
// cursor points at nothing, `back` what Esc closes, `first` where the cursor starts, `numbered` what
// the number keys pick. `auto: false` keeps the cursor away until a key asks for it: in a debate Enter
// with no word picked moves on to the next statement. `linear` steps through items in reading order,
// for words in a running line.
const LAYERS = [
  { root: "#boot-notice", next: () => $("#boot-notice").click(), back: () => $("#boot-notice").click() },
  { root: "#log" }, // takes its keys itself (onKey); nothing under it is pointed at while it is open
  // A new game's question over the title starts on keeping the game.
  { root: "#title .ask", items: () => all("#title .ask button"), first: "#title .ask .back", back: () => $("#title .ask .back").click() },
  // Enter with the cursor on nothing picks the top item, where the menu's own cursor rests (opening.css).
  { root: "#title", items: () => all("#title .menu button"), next: () => all("#title .menu button")[0].click(), ownCursor: true },
  { root: "#library", items: () => all("#library button"), back: () => $("#library .library-back").click() },
  { root: "#chronicle-recap", items: () => all("#chronicle-recap .go"), next: () => $("#chronicle-recap .go").click() },
  { root: "#flash:is(.intertitle, .discovery)" },
  // Over the opening's table while the cast talk at it. A line held under a quiz's options (talk.js holdLine)
  // waits for no tap, and the options over it take the keys.
  { root: "#dialogue:not(.held)", next: () => $("#dialogue").click() },
  { root: "#opening", next: () => $("#opening").click() },
  { root: "#overlay", items: () => all("#overlay button") },
  { root: "#sheet", next: () => $("#sheet").click() },
  { root: "#bubble", items: () => all("#bubble .actions button"), back: () => $("#bubble .back").click() },
  { root: "#dossier", items: () => all("#dossier nav button, #dossier .pane button"), first: "#dossier nav .on",
    back: () => { const back = $("#dossier .pane .back"); if (back) back.click(); else closeDossier(); } },
  { root: "#rebut", items: () => all("#rebut .opt, #rebut .pages .turn, #rebut .asks .ask, #rebut .back"), numbered: "#rebut .list .opt",
    back: () => { const back = $("#rebut .back"); if (shown(back)) back.click(); } },
  { root: "#investigation", items: () => all("#investigation .pile, #investigation .skip, #investigation .go"), first: "#investigation .pile.guided, #investigation .pile.ready, #investigation .go" },
  { root: "#choices", items: () => all("#choices .choice, #choices .pages .turn, #choices .recon-bar button, #choices .asks .ask"),
    numbered: "#choices .choice" },
  { root: "#panel", items: () => all("#statement .kw, #statement .qw"), numbered: "#statement .kw, #statement .qw", next: () => $("#panel").click(),
    auto: false, linear: true, carry: false },
];

function frontLayer() {
  return LAYERS.find((layer) => shown($(layer.root))) || null;
}

const itemsOf = (layer) => (layer && layer.items ? layer.items() : []);

// ---- the cursor ----------------------------------------------------------------

const cursor = { el: null, layer: null, index: -1, keyboard: false };
const arrow = document.createElement("span");
arrow.id = "cursor";
arrow.hidden = true;
arrow.setAttribute("aria-hidden", "true");
arrow.innerHTML = sprite("right");
$("#stage").append(arrow);

// Where `el` is drawn, with its centre. A red word leans with its statement (hud.css #statement), so
// this is the upright box round the turned word.
function rectOf(el) {
  const { left, top, right, bottom, width, height } = el.getBoundingClientRect();
  return { left, top, right, bottom, width, height, x: (left + right) / 2, y: (top + bottom) / 2 };
}

// Small things on the board and words in a line get the arrow above them, pointing down; a framed
// button or card gets it at its left, pointing right, as in a dot game's menu. The notebook's tabs and
// slots sit too close together for an arrow and are marked by their ring alone.
function arrowPlace(el) {
  if (el.closest("#dossier, #title")) return null;
  return el.matches(".pile, .kw, .qw") ? "above" : "side";
}

function placeArrow(el) {
  const place = el ? arrowPlace(el) : null;
  arrow.hidden = !place;
  if (!place) return;
  arrow.className = place;
  const r = rectOf(el);
  const w = arrow.offsetWidth, h = arrow.offsetHeight, gap = 4;
  let x, y;
  if (place === "side") {
    x = Math.max(w / 2 + 2, r.left - gap - w / 2); // with no room at the left it overlaps the frame
    y = r.y;
  } else {
    x = r.x;
    y = Math.max(w / 2 + 2, r.top - gap - w / 2); // turned a quarter, its height is its width
  }
  arrow.style.left = `${Math.round(x - w / 2)}px`;
  arrow.style.top = `${Math.round(y - h / 2)}px`;
}

function point(el, layer, items) {
  if (cursor.el !== el) {
    if (cursor.el) cursor.el.classList.remove("kb");
    if (el) el.classList.add("kb");
  }
  cursor.el = el;
  cursor.layer = layer;
  cursor.index = el ? items.indexOf(el) : -1;
  placeArrow(el && !layer.ownCursor ? el : null);
}

function firstItem(layer, items) {
  const start = layer.first && $(layer.first);
  return items.includes(start) ? start : items[0] || null;
}

// Screens redraw their buttons (a pile turned, a card placed, a notebook tab opened): the cursor then
// keeps its place in the list, unless the screen says the new items are another set (`carry: false`).
// When a new screen comes up while the keyboard is in use, the cursor starts on its first item.
function sync() {
  const layer = frontLayer();
  const items = itemsOf(layer);
  let el = cursor.el;
  if (el && !(layer === cursor.layer && items.includes(el))) {
    const carry = layer && layer === cursor.layer && layer.carry !== false && cursor.index >= 0 && items.length;
    el = carry ? items[Math.min(cursor.index, items.length - 1)] : null;
  }
  if (!el && cursor.keyboard && layer && layer.auto !== false) el = firstItem(layer, items);
  point(el, layer, items);
}

// While the cursor is up it is kept on its target every frame: targets slide in, turn with their page
// and get redrawn. Nothing runs while it is down.
let frame = 0;

function watch() {
  frame = 0;
  sync();
  if (cursor.keyboard || cursor.el) frame = requestAnimationFrame(watch);
}

function wake() {
  if (!frame) frame = requestAnimationFrame(watch);
}

// ---- moving ------------------------------------------------------------------

const DIRS = { up: [0, -1], down: [0, 1], left: [-1, 0], right: [1, 0] };

// The nearest item that way, straight lines weighing more than slants. With nothing that way the
// cursor wraps round to the far side, staying as near its own row or column as it can (unless `wrap`
// is off, when there is then nothing).
function nearest(items, from, dir, wrap = true) {
  const [ax, ay] = DIRS[dir];
  const c = rectOf(from);
  let best = null, score = Infinity, back = null, backScore = Infinity;
  for (const el of items) {
    if (el === from) continue;
    const p = rectOf(el);
    const dx = p.x - c.x, dy = p.y - c.y;
    const along = dx * ax + dy * ay, across = Math.abs(dx * ay - dy * ax);
    if (along > 1 && along + across * 2 < score) { best = el; score = along + across * 2; }
    if (along < -1 && across * 4 + along < backScore) { back = el; backScore = across * 4 + along; }
  }
  return best || (wrap ? back : null);
}

function step(items, from, by) {
  return items[(items.indexOf(from) + by + items.length) % items.length];
}

// A list turned in pages (pages.js) is walked as one list. Past the last item of a page that way (in
// reading order for Tab, along the list for left and right, anywhere on the screen for up and down)
// the page turns and the cursor lands on the first item of the next page, or the last of the one
// before. On the page turner's own arrows, left and right turn the page. Null when no page turns.
const FORWARD = { right: 1, down: 1, next: 1, left: -1, up: -1, prev: -1 };

function acrossPages(layer, items, from, how) {
  const list = pagedListOf(from);
  if (!list) return null;
  const by = FORWARD[how];
  if (from.matches(".pages .turn")) {
    if (how !== "left" && how !== "right" || !turnPage(list, by)) return null;
    return from.disabled ? [...from.parentElement.querySelectorAll(".turn")].find((b) => !b.disabled) : from;
  }
  const inList = items.filter((el) => list.contains(el));
  const ahead = how === "next" || how === "prev" ? inList[inList.indexOf(from) + by]
    : nearest(how === "left" || how === "right" ? inList : items, from, how, false);
  if (ahead) return ahead;
  if (!turnPage(list, by)) return null;
  const now = itemsOf(layer).filter((el) => list.contains(el));
  return by > 0 ? now[0] : now[now.length - 1];
}

function move(layer, how) {
  const items = itemsOf(layer);
  if (!items.length) {
    const list = pagedListIn($(layer.root));
    if (list && (how === "left" || how === "right")) turnPage(list, FORWARD[how]);
    return;
  }
  const from = cursor.layer === layer && items.includes(cursor.el) ? cursor.el : null;
  let to;
  if (!from) to = how === "prev" || how === "up" || how === "left" ? (layer.linear ? items[items.length - 1] : firstItem(layer, items)) : firstItem(layer, items);
  else if (layer.linear) to = step(items, from, FORWARD[how]);
  else to = acrossPages(layer, items, from, how) || (how === "next" || how === "prev" ? step(items, from, FORWARD[how]) : nearest(items, from, how) || from);
  point(to, layer, itemsOf(layer));
}

// ---- keys ----------------------------------------------------------------------

function keyOf(e) {
  const keys = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", Enter: "confirm", Escape: "back",
    PageUp: "pageUp", PageDown: "pageDown" };
  if (keys[e.key]) return keys[e.key];
  if (e.key === "Tab") return e.shiftKey ? "prev" : "next";
  // Letters by their place on the keyboard, so they work with a Korean input method switched on.
  const codes = { Space: "confirm", KeyZ: "confirm", KeyX: "back", KeyS: "skip", KeyA: "auto", KeyD: "notebook", KeyL: "log", KeyM: "mute",
    KeyP: "portrait", Minus: "quieter", NumpadSubtract: "quieter", Equal: "louder", NumpadAdd: "louder" };
  if (codes[e.code]) return codes[e.code];
  const digit = /^(?:Digit|Numpad)([1-9])$/.exec(e.code);
  return digit ? Number(digit[1]) : null;
}

// The notebook button can be pressed when it is on screen and nothing lies over it (the opening's
// table and the title cover it).
function notebookReachable() {
  const emblem = $("#emblem");
  if (!shown(emblem)) return false;
  const r = emblem.getBoundingClientRect();
  return emblem.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
}

function confirm(layer) {
  if (cursor.el && cursor.layer === layer && cursor.el.isConnected) return cursor.el.click();
  if (layer.next) return layer.next();
  if (itemsOf(layer).length) move(layer, "next"); // the first press shows where the cursor is
}

function pick(layer, n) {
  if (!layer.numbered) return;
  const el = all(layer.numbered)[n - 1];
  if (!el) return;
  point(el, layer, itemsOf(layer));
  el.click();
}

function onKey(e) {
  if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
  const key = keyOf(e);
  if (key === null) return;
  e.preventDefault();
  // A button the mouse pressed keeps the browser's focus, and Space or Enter would press it again.
  if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
  const moving = key in DIRS || key === "next" || key === "prev" || key === "pageUp" || key === "pageDown";
  if (e.repeat && !moving) return; // holding a key down does not skip through the story
  if (key === "mute") return toggleMute();
  if (key === "quieter" || key === "louder") return stepVolume(key === "louder" ? 1 : -1);
  if (key === "portrait") return togglePortrait();
  if (key === "log") { if (shown($("#log-toggle"))) $("#log-toggle").click(); return; }
  if (logOpen()) {
    if (key === "back") closeLog();
    else if (key === "up" || key === "down" || key === "pageUp" || key === "pageDown") scrollLog(key);
    return;
  }
  if (shown($("#chronicle-recap")) && ["up", "down", "pageUp", "pageDown"].includes(key)) {
    const list = $("#chronicle-recap .list");
    const distance = key.startsWith("page") ? list.clientHeight : 48;
    list.scrollTop += key === "up" || key === "pageUp" ? -distance : distance;
    return;
  }
  if (key === "pageUp" || key === "pageDown") return;
  if (key === "skip") { if (shown($("#skip"))) $("#skip").click(); return; }
  if (key === "auto") { if (shown($("#auto"))) $("#auto").click(); return; }
  if (key === "notebook") { if (notebookReachable()) $("#emblem").click(); return; }
  const layer = frontLayer();
  if (!layer) return;
  cursor.keyboard = true;
  if (moving) move(layer, key);
  else if (key === "confirm") confirm(layer);
  else if (key === "back") {
    if (layer.back) layer.back();
    else if (layer.auto === false) point(null, layer, []); // a debate: put the word down again
  } else pick(layer, key);
  wake();
}

// The mouse takes the cursor over: it points at what the mouse rests on, and goes when the mouse is
// over nothing pickable. Only real movement counts; a screen redrawn under a still mouse does not.
let lastMouse = null;

function onPointerMove(e) {
  if (e.pointerType !== "mouse") return;
  if (lastMouse && lastMouse[0] === e.screenX && lastMouse[1] === e.screenY) return;
  lastMouse = [e.screenX, e.screenY];
  cursor.keyboard = false;
  const layer = frontLayer();
  const items = itemsOf(layer);
  const over = items.find((el) => el.contains(e.target)) || null;
  if (over !== cursor.el) point(over, layer, items);
  if (over) wake();
}

// A finger on the screen puts the cursor away.
function onPointerDown(e) {
  if (e.pointerType === "mouse") return;
  cursor.keyboard = false;
  point(null, null, []);
}

addEventListener("keydown", onKey);
addEventListener("pointermove", onPointerMove, { passive: true });
addEventListener("pointerdown", onPointerDown, { passive: true });
