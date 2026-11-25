// Investigation between dialogue and debate: card piles lie face down on the board's rooms and
// beside the people's chips at the edges of the table. Tapping a room's pile walks the player's
// piece there through the doors (walk.js); a person's pile is turned where the piece stands. Either
// way the screen asks the engine to turn the pile over (`investigate`) and deals the cards it
// answers with into the notebook. When every pile is turned the trial can begin (`begin_trial`).
// The engine decides both; this screen only draws `state.piles` and asks. The cards a pile turns up lie
// face up over the table while the one looking at them with the player says the lines the engine
// sends with them (`lines`), then go into the notebook. The skip button passes over the talk, and
// every pile still face down can be turned at once (skipPiles).
// The engine tells nothing of an unturned pile but where it lies, so every face-down pile is drawn
// alike and an empty one is found out only by turning it over.
const WALK_SQUARE_MS = 60; // a walk's pace: the time it takes to cross one board square
const WALK_MAX_MS = 1600; // a longer walk is sped up to take this long
const STEP_MS = 75; // the piece moves in dot hops, one this often at any pace
const STAIRS_MS = 240; // the piece is out of sight this long on a flight of stairs

let investigating = false; // a pile is being visited or the trial is being asked for
let pieceRoom = null; // the room the player's piece stands in

// The face of a turned pile: its top card's art.
function pileFace(pile) {
  const top = state.evidence.find((e) => e.id === pile.cards[0]);
  return `<span class="px paper up">${entryIcon(top, 16)}</span>`;
}

// A turned pile shows its top card, or an empty slot once its dud has been turned.
function pileHtml(pile) {
  let cards;
  if (!pile.flipped) {
    const back = state.card_back ? `<img class="picture" src="${state.card_back}" alt="">` : sprite("card");
    cards = `<span class="card">${back}</span>`;
  } else if (pile.cards.length) cards = pileFace(pile);
  else cards = `<span class="card">${sprite("slot")}</span>`;
  const blocked = pile.available === false && !pile.flipped;
  const cls = [pile.flipped && "flipped", blocked && "locked", pile.available && "ready"]
    .filter(Boolean).join(" ");
  return `<button class="pile ${cls}" data-pile="${pile.id}" aria-label="${esc(pile.name)}"` +
    `${pile.flipped || blocked ? " disabled" : ""}>${cards}</button>`;
}

function seatHtml(pile) {
  if (pile.kind === "off_board") return `<div class="seat off-board">${pileHtml(pile)}<span>${esc(pile.name)}</span></div>`;
  return `<div class="seat"><span class="px chip" style="--c:${personColor(pile.id)}" title="${esc(pile.name)}">` +
    `${faceToken(pile.id, 24)}</span>${pileHtml(pile)}</div>`;
}

function renderInvestigation() {
  const box = $("#investigation");
  const board = state.board;
  const places = new Map();
  const seats = [];
  for (const pile of state.piles) {
    if (pile.kind === "place") {
      const room = pile.room ?? pile.id;
      if (!places.has(room)) places.set(room, []);
      places.get(room).push(pile);
    } else seats.push(pile);
  }
  const wrap = box.querySelector(".board-wrap");
  wrap.style.setProperty("--board-aspect", board.width / board.height);
  // Piles and the piece on the board take a dot that suits the board's squares: a large board drawn
  // small (a phone held upright) gets one-pixel dots so its piles still fit inside the rooms.
  const square = wrap.getBoundingClientRect().width / board.width;
  const dot = Math.max(1, Math.min(Math.floor(square / 7), parseFloat(getComputedStyle(box).getPropertyValue("--dot"))));
  wrap.style.setProperty("--dot", `${dot}px`);
  box.querySelector(".piece").style.setProperty("--dot", `${dot}px`);
  wrap.innerHTML = renderBoard(board, state.scene.place_id) + [...places].map(([room, piles]) => {
    const at = boardSpot(board, room);
    return `<div class="spot" data-room="${room}" style="left:${at.x * 100}%; top:${at.y * 100}%">${piles.map(pileHtml).join("")}</div>`;
  }).join("");
  clearRoomNames(wrap, board);
  const half = Math.ceil(seats.length / 2);
  box.classList.toggle("has-off-board", seats.some((p) => p.kind === "off_board"));
  box.querySelector(".seats.a").innerHTML = seats.slice(0, half).map(seatHtml).join("");
  box.querySelector(".seats.b").innerHTML = seats.slice(half).map(seatHtml).join("");
  const done = state.piles.every((p) => p.flipped);
  const autoBegin = box.classList.contains("ordered");
  box.querySelector(".skip").hidden = autoBegin || done;
  box.querySelector(".go").hidden = autoBegin || !done;
  placePiece();
}

// The board as drawn in the table: where its top-left corner is and how many pixels a square takes
// each way, to turn board squares into the piece's pixels and back.
function boardFrame() {
  const box = $("#investigation");
  const table = box.querySelector(".table").getBoundingClientRect();
  const wrap = box.querySelector(".board-wrap").getBoundingClientRect();
  return { left: wrap.left - table.left, top: wrap.top - table.top,
    sx: wrap.width / state.board.width, sy: wrap.height / state.board.height };
}

// Where the piece stands in a room, as its middle in board squares ({room, x, y}). Beside the room's
// pile so the pile stays in view: right of it, or left of it when the room ends first (room names
// sit at the left), their bottoms level. At the room's spot when the room has no pile. Its middle is
// kept inside the room, since the walk there must stay on the room's floor.
function standing(roomId) {
  const box = $("#investigation");
  const room = state.board.rooms.find((r) => r.id === roomId);
  const f = boardFrame();
  const piece = box.querySelector(".piece");
  const w = piece.offsetWidth / f.sx, h = piece.offsetHeight / f.sy;
  const spot = box.querySelector(`.spot[data-room="${roomId}"]`);
  const pile = spot?.querySelector(".ready") ?? spot?.querySelector(".pile");
  let x, y;
  if (pile) {
    const wrap = box.querySelector(".board-wrap").getBoundingClientRect();
    const r = pile.getBoundingClientRect();
    const gap = 4 / f.sx;
    x = (r.right - wrap.left) / f.sx + gap + w / 2;
    if (x + w / 2 > room.x + room.w) x = (r.left - wrap.left) / f.sx - gap - w / 2;
    y = (r.bottom - wrap.top) / f.sy - h / 2;
  } else {
    const at = boardSpot(state.board, roomId);
    x = at.x * state.board.width;
    y = at.y * state.board.height;
  }
  // Half a square from the walls, or the room's middle where it is narrower than a square.
  const inside = (v, lo, size) => Math.min(Math.max(v, lo + Math.min(0.5, size / 2)), lo + size - Math.min(0.5, size / 2));
  return { room: roomId, x: inside(x, room.x, room.w), y: inside(y, room.y, room.h) };
}

// The piece's left and top, in pixels of the table, for its middle at `at` (board squares).
function piecePlace(at, f = boardFrame()) {
  const piece = $("#investigation .piece");
  return { left: `${Math.round(f.left + at.x * f.sx - piece.offsetWidth / 2)}px`,
    top: `${Math.round(f.top + at.y * f.sy - piece.offsetHeight / 2)}px` };
}

function placePiece() {
  Object.assign($("#investigation .piece").style, piecePlace(standing(pieceRoom)));
}

// Walks the piece through `points` (walkPath). Each straight run takes time in proportion to its
// length and is taken in dot hops (STEP_MS); a walk longer than WALK_MAX_MS is sped up to fit it, so
// a long way round does not keep the player waiting. On a flight of stairs the piece is out of sight
// for a moment and comes out at the other room's flight.
async function walkPiece(points) {
  const piece = $("#investigation .piece");
  const f = boardFrame();
  const length = (a, b) => Math.abs(b.x - a.x) + Math.abs(b.y - a.y);
  const squares = points.reduce((sum, p, i) => sum + (i && !p.stairs ? length(points[i - 1], p) : 0), 0);
  const pace = Math.min(WALK_SQUARE_MS, WALK_MAX_MS / squares);
  const runs = [[points[0]]];
  for (const p of points.slice(1)) {
    if (p.stairs) runs.push([]);
    runs[runs.length - 1].push(p);
  }
  for (const [i, run] of runs.entries()) {
    if (i) {
      piece.style.visibility = "hidden";
      await wait(STAIRS_MS);
    }
    Object.assign(piece.style, piecePlace(run[0], f), { visibility: "" });
    if (run.length < 2) continue;
    const ms = run.map((p, j) => (j ? length(run[j - 1], p) * pace : 0));
    const total = ms.reduce((a, b) => a + b);
    let t = 0;
    const frames = run.map((p, j) => {
      t += ms[j];
      const hops = Math.max(1, Math.round((ms[j + 1] || 0) / STEP_MS));
      return { ...piecePlace(p, f), offset: t / total, easing: `steps(${hops})` };
    });
    Object.assign(piece.style, piecePlace(run[run.length - 1], f));
    await piece.animate(frames, { duration: total }).finished;
  }
}

// Walks the piece from the room it stands in to the pile of room `roomId`; with reduced motion it is
// simply there.
async function walkTo(roomId) {
  const from = standing(pieceRoom), to = standing(roomId);
  pieceRoom = roomId;
  if (reducedMotion()) return placePiece();
  const path = walkPath(state.board, from, to, stairsSpot);
  // The engine refuses a board with a room that cannot be reached (verify_board), so this is seen
  // only on a case served with --allow-invalid: the piece is set down in the room, and the log says why.
  if (!path) {
    console.warn(`no way through the board from ${from.room} to ${roomId}`);
    return placePiece();
  }
  await walkPiece(path);
}

async function investigationAct(action) {
  const res = await api("/api/act", action);
  accept(res.state);
  return res;
}

async function playFoundPile(res, from) {
  if (res.result !== "found") throw new Error(`investigate rejected: ${res.reason}`);
  if (!res.cards.length) return drawDud(from);
  if (res.lines.length) mode = "scene";
  await drawEntries(res.cards, from, res.lines);
}

async function visitPile(id, act, playPile, { resume = false } = {}) {
  if (investigating) return false;
  const pile = state.piles.find((p) => p.id === id);
  if (!pile || (!resume && (pile.flipped || pile.available === false))) return false;
  const previousRoom = pieceRoom;
  investigating = true;
  try {
    if (!resume && pile.kind === "place") await walkTo(pile.room ?? id);
    const res = resume ? null : await act({ type: "investigate", pile: id });
    const r = $(`#investigation .pile[data-pile="${id}"]`).getBoundingClientRect();
    await playPile(res, { x: r.left + r.width / 2, y: r.top + r.height / 2, name: pile.name });
    if (!$("#dossier").hidden) renderDossier();
    renderInvestigation();
    return true;
  } catch (error) {
    pieceRoom = state.investigation_room ?? previousRoom;
    renderInvestigation();
    console.warn("investigate failed", error);
    return false;
  } finally {
    mode = "investigate";
    reachedPick();
    investigating = false;
  }
}

// Turns every face-down pile with the same `investigate` a tap sends, pile by pile, without the walk
// and the deal: what is found goes straight into the notebook. The first request that fails or is
// refused stops the skip, so that pile and any after it stay face down on the table (the failed one
// shakes, and the failure is logged) rather than being passed over.
async function skipPiles() {
  if (investigating) return;
  investigating = true;
  let failed = null;
  const skippedIds = [];
  for (const pile of state.piles.filter((p) => !p.flipped)) {
    let res;
    try {
      res = await investigationAct({ type: "investigate", pile: pile.id });
    } catch (e) {
      console.warn(`investigate ${pile.id} failed`, e);
      failed = pile.id;
      break;
    }
    if (res.result !== "found") {
      console.warn("investigate rejected", res);
      failed = pile.id;
      break;
    }
    for (const c of res.cards) skippedIds.push(c.id);
  }
  renderInvestigation();
  if (failed) $(`#investigation .pile[data-pile="${failed}"]`).classList.add("failed");
  if (skippedIds.length) {
    pulseEmblem(skippedIds);
    if (!$("#dossier").hidden) renderDossier();
  }
  investigating = false;
}

// Shows the investigation and resolves once the engine has started the trial.
async function investigate({ act = investigationAct, playPile = playFoundPile, autoBegin = false } = {}) {
  const box = $("#investigation");
  pieceRoom = state.investigation_room ?? state.scene.place_id;
  box.classList.toggle("ordered", autoBegin);
  box.querySelector(".piece").innerHTML = sprite("det");
  $("#stage").classList.add("investigating");
  box.querySelector(".skip").onclick = skipPiles;
  box.hidden = false;
  renderInvestigation();
  // Room names are measured to keep piles off them; measure again in the dot font once it is in.
  document.fonts.ready.then(() => { if (!box.hidden) renderInvestigation(); });
  mode = "investigate";
  reachedPick();
  return new Promise((resolve) => {
    const begin = async () => {
      if (investigating) return;
      investigating = true;
      try {
        const res = await act({ type: "begin_trial" });
        if (res.result !== "started") throw new Error(`begin_trial rejected: ${res.reason ?? res.error}`);
        closeDossier();
        hideInvestigation();
        resolve();
      } catch (error) {
        renderInvestigation();
        if (state.piles.every((p) => p.flipped)) box.querySelector(".go").hidden = false;
        console.warn(error);
      } finally {
        investigating = false;
      }
    };
    const beginIfReady = () => {
      if (autoBegin && state.piles.every((p) => p.flipped)) begin();
    };
    box.querySelector(".go").onclick = begin;
    box.onclick = async (event) => {
      const id = event.target.closest(".pile")?.dataset.pile;
      if (id && await visitPile(id, act, playPile)) beginIfReady();
    };
    if (state.active_pile) visitPile(state.active_pile, act, playPile, { resume: true }).then(beginIfReady);
    else beginIfReady();
  });
}

function hideInvestigation() {
  const box = $("#investigation");
  box.hidden = true;
  box.onclick = null;
  $("#stage").classList.remove("investigating");
}

addEventListener("resize", () => { if (!$("#investigation").hidden) renderInvestigation(); });
