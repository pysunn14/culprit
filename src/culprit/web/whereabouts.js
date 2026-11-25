// The notebook's timetable (시간표) and the people and things laid on its map (지도): who and what was where at each
// time slot, as far as the scenario card, the cards found, the records and the solved beats tell. The engine lays it
// out (state.whereabouts, whereabouts.py) and this file only draws it, so a cell or a room shows the marks the engine
// sent and nothing worked out from them.
// A mark puts someone or something in a room at a slot (`place`), out of a room (`negated`), or a thing in someone's
// hands (`holder`). A mark taken from a remark on record names who said it (`speaker`); that face is drawn in a speech
// bubble beside it, so what someone said stays apart from what the trial has settled. A room is drawn with a tile of
// its floor as the map paints it, so the same room reads alike down a column and on the board.

let timesFrom = 0; // the first slot in view when the timetable cannot show every slot
let mapSlot = null; // the slot the map lays out; until one is picked, the first slot anyone is placed at

// The narrowest a slot column gets: a room name of three syllables beside its floor tile on one line (a longer one
// takes two lines).
const SLOT_MIN_PX = 72;

function marksOf(subject, slot) {
  return state.whereabouts.marks.filter((m) => m.subject === subject && m.slot === slot);
}

// One tile of a room's floor, drawn with the board's own pattern.
function floorTile(roomId) {
  const room = state.board.rooms.find((r) => r.id === roomId);
  return `<svg class="floor" viewBox="0 0 8 8" shape-rendering="crispEdges" aria-hidden="true">` +
    `<rect width="8" height="8" fill="url(#b-${floorOf(state.board, room)})"/></svg>`;
}

// Who said it, as their face in a speech bubble; nothing for a mark that is no remark.
function saidBy(mark, n) {
  return mark.speaker ? `<span class="by" title="${esc(person(mark.speaker).name)}">${faceToken(mark.speaker, n)}</span>` : "";
}

function chipOf(id, n) {
  return `<span class="px chip" style="--c:${personColor(id)}" title="${esc(person(id).name)}">${faceToken(id, n)}</span>`;
}

// Where a mark puts its subject: a room by its floor and name, or the holder of a thing.
function whereHtml(mark) {
  return `<span class="where">${mark.holder ? chipOf(mark.holder, 10) : `${floorTile(mark.place)}<span class="room">${esc(roomName(mark.place))}</span>`}</span>`;
}

// A cell: where the subject was, or, when only that is known, the rooms it was not in, struck through.
function cellHtml(subject, slot) {
  const marks = marksOf(subject, slot);
  const there = marks.find((m) => !m.negated);
  const shown = there ? [there] : marks;
  return `<span class="cell">` + shown.map((m) =>
    `<span class="mark${m.negated ? " not" : ""}">${whereHtml(m)}${saidBy(m, 8)}</span>`).join("") + `</span>`;
}

function itemIcon(item, n) {
  return item.image ? pixImg(item.image, n) : sprite("box");
}

// The timetable: a row per person, then a row per thing whose whereabouts are known, and a column per slot. Held
// where not every slot fits, it shows as many neighbouring slots as fit, moved one slot at a time by a bar under it
// like the notebook's page turner (a dot per place the slots can be moved to) or a swipe sideways, so slots next to
// each other can always be read together. More rows than the pane holds are turned in pages (pages.js). A slot's head
// (its name and clock time, or the clock time alone: ``slotHtml``) opens the map at that slot.
function renderTimes(pane, page) {
  const w = state.whereabouts;
  const slots = w.slots;
  if (!slots.length) {
    pane.innerHTML = '<p class="empty">없음</p>';
    return;
  }
  let cols = slots.length;
  let from = 0;
  const draw = () => {
    from = Math.min(Math.max(timesFrom, 0), slots.length - cols);
    const shown = slots.slice(from, from + cols);
    const row = (head, subject) => head + shown.map((s) => cellHtml(subject, s.id)).join("");
    const people = w.people.map((id) => row(`<span class="who">${chipOf(id, 16)}</span>`, id));
    const things = w.items.map((item) => row(`<span class="who thing"><span class="art">${itemIcon(item, 16)}</span>` +
      `<b>${esc(item.name)}</b></span>`, item.id));
    const moves = slots.length - cols + 1;
    const bar = moves > 1 ? `<div class="pages slots-bar"><button class="px turn" data-by="-1" aria-label="앞 시각"${from ? "" : " disabled"}>` +
      `${sprite("left")}</button><span class="dots">${Array.from({ length: moves }, (_, i) => `<i class="${i === from ? "on" : ""}"></i>`).join("")}` +
      `</span><button class="px turn" data-by="1" aria-label="다음 시각"${from + 1 < moves ? "" : " disabled"}>${sprite("right")}</button></div>` : "";
    pane.innerHTML = `<div class="times" style="--cols:${cols}"><div class="head"><span class="corner"></span>` +
      shown.map((s) => `<button class="px when" data-slot="${s.id}">${slotHtml(s)}</button>`).join("") + `</div>` +
      `<div class="list rows">${[...people, ...(things.length ? [`<i class="rule" data-keep></i>`] : []), ...things].join("")}</div>${bar}</div>`;
  };
  draw();
  while (cols > 1 && pane.querySelector(".times .when").offsetWidth < SLOT_MIN_PX) {
    cols -= 1;
    draw();
  }
  timesFrom = from;
  const times = pane.querySelector(".times");
  const rows = times.querySelector(".rows");
  pageList(rows, { start: page, room: times });
  times.querySelectorAll(".slots-bar .turn").forEach((b) => { b.onclick = () => { timesFrom += Number(b.dataset.by); renderDossier(); }; });
  times.querySelectorAll(".when").forEach((b) => {
    b.onclick = () => { mapSlot = b.dataset.slot; dossierTab = "map"; renderDossier(); };
  });
  // A sideways swipe moves the slots when the rows are not turned in pages themselves (pages.js takes it then).
  if (cols < slots.length && !canTurn(rows, 1) && !canTurn(rows, -1)) swipeSlots(times);
}

function swipeSlots(el) {
  let from = null;
  el.addEventListener("pointerdown", (ev) => { from = ev.pointerType === "mouse" ? null : [ev.clientX, ev.clientY]; });
  el.addEventListener("pointerup", (ev) => {
    if (!from) return;
    const dx = ev.clientX - from[0], dy = ev.clientY - from[1];
    from = null;
    if (Math.abs(dx) < SWIPE_PX || Math.abs(dx) < Math.abs(dy) * 1.5) return;
    timesFrom += dx < 0 ? 1 : -1;
    renderDossier();
  });
}

// The slot the map shows: the one picked last, else the first slot anyone or anything is placed at.
function shownSlot() {
  const w = state.whereabouts;
  if (mapSlot && w.slots.some((s) => s.id === mapSlot)) return mapSlot;
  const placed = w.slots.find((s) => w.marks.some((m) => m.slot === s.id && m.place && !m.negated));
  return (placed || w.slots[0]).id;
}

// The map's slot picker: the slots (``slotHtml``) with the shown one lit, as many as fit, and an arrow each way that
// moves one slot.
function whenBar(slot) {
  const slots = state.whereabouts.slots;
  const at = slots.findIndex((s) => s.id === slot);
  return `<div class="when-bar"><button class="px turn" data-by="-1" aria-label="앞 시각"${at ? "" : " disabled"}>${sprite("left")}</button>` +
    `<div class="slots">${slots.map((s) => `<button class="px when${s.id === slot ? " on" : ""}" data-slot="${s.id}">${slotHtml(s)}</button>`).join("")}</div>` +
    `<button class="px turn" data-by="1" aria-label="다음 시각"${at < slots.length - 1 ? "" : " disabled"}>${sprite("right")}</button></div>`;
}

// Who and what is known to have been in each room at the slot: people as their chips, things as their icons, each in a
// heap over its room (board.js crowdHtml).
function crowdsHtml(slot) {
  const w = state.whereabouts;
  const board = state.board;
  const placed = w.marks.filter((m) => m.slot === slot && m.place && !m.negated);
  const items = Object.fromEntries(w.items.map((i) => [i.id, i]));
  return board.rooms.filter((r) => placed.some((m) => m.place === r.id)).map((r) => crowdHtml(board, r.id,
    placed.filter((m) => m.place === r.id).map((m) => `<span class="token">${items[m.subject]
      ? `<span class="px paper thing">${itemIcon(items[m.subject], 12)}</span>` : chipOf(m.subject, 16)}${saidBy(m, 8)}</span>`))).join("");
}

function renderMap(pane) {
  const board = state.board;
  const slots = state.whereabouts.slots;
  const slot = slots.length ? shownSlot() : null;
  pane.innerHTML = `<div class="map-tab">${slot === null ? "" : whenBar(slot)}<div class="map-room">` +
    `<div class="px map" style="--board-aspect:${board.width / board.height}"><div class="on-board">` +
    `${renderBoard(board, state.scene.place_id)}${slot === null ? "" : crowdsHtml(slot)}</div></div></div>${boardLegend()}</div>`;
  if (slot === null) return;
  const at = slots.findIndex((s) => s.id === slot);
  pane.querySelectorAll(".when-bar .turn").forEach((b) => { b.onclick = () => { mapSlot = slots[at + Number(b.dataset.by)].id; renderDossier(); }; });
  pane.querySelectorAll(".when-bar .when").forEach((b) => { b.onclick = () => { mapSlot = b.dataset.slot; renderDossier(); }; });
  fitWhenBar(pane.querySelector(".when-bar"), at);
  const wrap = pane.querySelector(".on-board");
  fitBoardDot(wrap, board, parseFloat(getComputedStyle(pane).getPropertyValue("--dot")));
  seatCrowds(wrap);
}

// Shows as many slot buttons as the bar holds, the picked one among them.
function fitWhenBar(bar, at) {
  const buttons = [...bar.querySelectorAll(".slots .when")];
  const room = bar.querySelector(".slots");
  let from = 0, to = buttons.length;
  const fits = () => room.scrollWidth <= room.clientWidth + 1;
  buttons.forEach((b) => { b.hidden = false; });
  while (!fits() && to - from > 1) {
    if (at - from > to - 1 - at) from += 1; else to -= 1;
    buttons.forEach((b, i) => { b.hidden = i < from || i >= to; });
  }
}
