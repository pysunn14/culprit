// The board game's own box (state.game_box), which the opening (opening.js) sets on the table, opens and unpacks,
// and which the result shows again once the game is over. Its two dot pictures share one canvas: the lid as it lies
// on the box, and the open box with the game inside, so the lid over the open box is the closed box. The title is
// not in the pictures: the game's title is printed on the lid in the game's font, set upright in a block the size of
// the parallelogram the pack gives and mapped onto it, since the box is drawn askew and its cover leans and slants.
// One picture so holds for any game a pack names.
//
// A pack without a box opens on the bare table (pack.py GameBox): that is the pack's choice, as a title picture is,
// and then nothing here runs and the table keeps no room for it.
//
// On the table the box stands in one of two places, which #opening[data-box] names and gamebox.css lays out:
//   center  closed, in the middle of the table, while the host welcomes the table to the game
//   side    open, at the side the table keeps for it; every part of the game comes out of it (boxMouth) and is
//           laid clear of it
// Its dots are whole device pixels, the largest that fit its place (--px), as the title picture's are. A move from
// one place to the other is played from where the box was to where it now stands, so it rests on whole dots.

const BOX_DROP_MS = 650; // the closed box set down on the table
const LID_MS = 900; // the lid lifted off and taken away
const BOX_SLIDE_MS = 550; // the open box pushed to the side
// How much of its room the box may take: the middle of the empty table, and the side kept for it.
const BOX_ROOM = { center: [0.9, 0.72], side: [0.92, 1] };

// The box's own pictures and title, built once per page and reused by the table and the result.
function boxPicture(gb, title) {
  const t = gb.title;
  const [ux, uy] = [t.top_right[0] - t.top_left[0], t.top_right[1] - t.top_left[1]];
  const [vx, vy] = [t.bottom_left[0] - t.top_left[0], t.bottom_left[1] - t.top_left[1]];
  const [w, h] = [Math.hypot(ux, uy), Math.hypot(vx, vy)];
  // The title block is w by h dots, set upright, then turned and slanted onto the corners: its x axis runs along
  // the top edge and its y axis down the left edge, a dot of the block a dot of the picture along each.
  const place = `--tx:${t.top_left[0]};--ty:${t.top_left[1]};--tw:${w};--th:${h};` +
    `--m:matrix(${ux / w},${uy / w},${vx / h},${vy / h},0,0)`;
  return `<img class="base" src="${gb.base}" alt="">` +
    `<div class="lid"><img src="${gb.lid}" alt=""><p class="title" style="${place}">${esc(title)}</p></div>`;
}

// Fills `el` with the box once, and resolves with its size in dots once its pictures are decoded.
async function drawBox(el, s) {
  const key = `${s.game_box.lid} ${s.game_box.base} ${s.game_title}`;
  if (el.dataset.drawn !== key) {
    el.dataset.drawn = key;
    el.innerHTML = boxPicture(s.game_box, s.game_title);
  }
  const lid = el.querySelector(".lid img");
  await Promise.all([...el.querySelectorAll("img")].map((img) => img.decode()));
  return [lid.naturalWidth, lid.naturalHeight];
}

// The largest whole number of device pixels per dot at which a picture of `size` dots fits `room` (CSS pixels),
// at least one device pixel.
function dotsThatFit([w, h], room) {
  const dpr = window.devicePixelRatio || 1;
  return Math.max(1, Math.floor(Math.min(room.w / w, room.h / h) * dpr)) / dpr;
}

function sizeBox(el, size, px) {
  el.style.setProperty("--px", `${px}px`);
  el.style.setProperty("--w", size[0]);
  el.style.setProperty("--h", size[1]);
}

// ---- on the table ---------------------------------------------------------------------------------

const tableBox = () => document.querySelector("#opening .gamebox");
let boxSize = null; // the box's size in dots once it has been drawn on the table

// The room the box has at its place, and where in it the box stands (`at`: its share of the room's spare width and
// height left of and above it). In the middle it is the stage, the box in the middle of it. At the side it is what
// gamebox.css keeps for it there, which --box-side names, as the screen's shape decides:
//   left  a column at the left of a wide screen, the box in the middle of it
//   foot  on a screen held upright, a strip under the stage that runs on down to the dialogue box's top edge, the box
//         standing on that edge at the right end, clear of the name tag at the left, so the cards lose little height
//         to it. The dialogue box's top is worked out from its place in the stylesheet, as it is often hidden.
//   edge  on a phone held sideways, too short to spare any room beside the cards: the box is pushed to the table's
//         left edge, half past it, at the foot, and the cards lie over it
function boxRoom(opening) {
  const stage = opening.querySelector(".stage");
  const at = opening.getBoundingClientRect();
  const r = stage.getBoundingClientRect();
  let room = { left: r.left, top: r.top, width: r.width, height: r.height, at: [0.5, 0.5] };
  const side = opening.dataset.box === "side" && getComputedStyle(opening).getPropertyValue("--box-side").trim();
  if (side === "left") {
    const left = parseFloat(getComputedStyle(stage).marginLeft);
    room = { ...room, left: r.left - left, width: left };
  } else if (side === "foot") {
    const talk = getComputedStyle(document.getElementById("dialogue"));
    const top = innerHeight - parseFloat(talk.bottom) - parseFloat(talk.minHeight);
    room = { ...room, top: r.bottom, height: top - r.bottom, at: [1, 1] };
  } else if (side === "edge") {
    room = { left: at.left - at.width / 2, top: r.top, width: at.width, height: Math.min(r.height, at.height * 0.34), at: [0.5, 1] };
    room.top = r.bottom - room.height;
  } else if (side) throw new Error(`unknown --box-side ${side}`);
  return { x: room.left - at.left, y: room.top - at.top, w: room.width, h: room.height, at: room.at };
}

// Stands the box in its room at the largest whole dots that fit.
function fitBox() {
  const opening = document.getElementById("opening");
  const el = tableBox();
  if (!opening.dataset.box || !boxSize || opening.hidden) return;
  const room = boxRoom(opening);
  const [fw, fh] = BOX_ROOM[opening.dataset.box];
  const px = dotsThatFit(boxSize, { w: room.w * fw, h: room.h * fh });
  sizeBox(el, boxSize, px);
  const dpr = window.devicePixelRatio || 1;
  const snap = (v) => Math.round(v * dpr) / dpr;
  el.style.left = `${snap(room.x + (room.w - boxSize[0] * px) * room.at[0])}px`;
  el.style.top = `${snap(room.y + (room.h - boxSize[1] * px) * room.at[1])}px`;
}
new ResizeObserver(fitBox).observe(document.getElementById("opening"));

// Puts the box at `place` ("center" closed, "side" open) at once, or takes it off the table (null).
async function standBox(s, place) {
  const opening = document.getElementById("opening");
  const el = tableBox();
  if (!s.game_box || !place) {
    delete opening.dataset.box;
    return;
  }
  boxSize = await drawBox(el, s);
  opening.dataset.box = place;
  el.classList.toggle("open", place === "side");
  fitBox();
}

// Plays a move of the box, or of its lid, to its end; a skip ends it at once where it would have ended.
function boxMove(el, keyframes, options) {
  if (reducedMotion()) return Promise.resolve();
  const move = el.animate(keyframes, options);
  return untilSkipped((done) => {
    move.finished.then(done, done);
    return () => move.finish();
  });
}

// The welcome: the closed box is set down in the middle of the table.
async function setBoxOnTable(s) {
  if (!s.game_box) return;
  await standBox(s, "center");
  const el = tableBox();
  const fall = -(el.offsetTop + el.offsetHeight);
  const bounce = parseFloat(el.style.getPropertyValue("--px")) * 3;
  await boxMove(el, [
    { transform: `translateY(${fall}px) rotate(-4deg)`, opacity: 0 },
    { transform: "translateY(0)", opacity: 1, offset: 0.7 },
    { transform: `translateY(${-bounce}px)`, offset: 0.85 },
    { transform: "none" },
  ], { duration: BOX_DROP_MS, easing: "ease-in" });
}

// The board step: the lid is lifted off and taken away, and the open box is pushed to the side of the table,
// where the game comes out of it. From where the box was in the middle it slides and shrinks to its side.
async function openBox(s) {
  const opening = document.getElementById("opening");
  if (opening.dataset.box !== "center") return;
  const el = tableBox();
  const lid = el.querySelector(".lid");
  const up = el.offsetHeight;
  // The box is open from the start of the move (the lid hidden, gamebox.css), and the move shows the lid on its way
  // up and off, so nothing is left to change once it ends or is skipped.
  el.classList.add("open");
  await boxMove(lid, [
    { transform: "none", opacity: 1, visibility: "visible" },
    { transform: `translate(0, ${-up * 0.3}px) scale(1.06)`, opacity: 1, visibility: "visible", offset: 0.45 },
    { transform: `translate(${up * 0.5}px, ${-up * 0.9}px) scale(1.12)`, opacity: 0, visibility: "visible" },
  ], { duration: LID_MS, easing: "ease-in-out" });
  const from = el.getBoundingClientRect();
  await standBox(s, "side");
  const to = el.getBoundingClientRect();
  await boxMove(el, [
    { transform: `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${from.width / to.width})` },
    { transform: "none" },
  ], { duration: BOX_SLIDE_MS, easing: "ease-in-out" });
}

// Where the parts of the game come out of the open box: the middle of its inside, on screen. Null while no box
// stands at the side, and the parts come from above the table as without one.
function boxMouth() {
  if (document.getElementById("opening").dataset.box !== "side") return null;
  const r = tableBox().getBoundingClientRect();
  return { x: (Math.max(r.left, 0) + r.right) / 2, y: r.top + r.height * 0.45 }; // the part on screen, at the edge
}

// A part of the game that comes out of the box toward the middle of the stage starts this far from it: the
// opening lays the board and the player's own role card there before they are measured.
function fromBoxToStage(box) {
  const mouth = boxMouth();
  if (!mouth) return null;
  const r = box.querySelector(".stage").getBoundingClientRect();
  return `translate(${Math.round(mouth.x - r.left - r.width / 2)}px, ${Math.round(mouth.y - r.top - r.height / 2)}px)`;
}

// ---- the result -----------------------------------------------------------------------------------

// The closed box over the result, at whole dots that fit above it.
async function showResultBox(s) {
  const el = document.querySelector("#overlay .gamebox");
  el.hidden = !s.game_box;
  if (!s.game_box) return;
  const size = await drawBox(el, s);
  const card = document.querySelector("#overlay .card");
  sizeBox(el, size, dotsThatFit(size, { w: card.offsetWidth, h: innerHeight * 0.4 }));
  if (!reducedMotion()) el.animate([{ transform: "translateY(-30px)", opacity: 0 }, { transform: "none", opacity: 1 }],
    { duration: BOX_DROP_MS, easing: "ease-out" });
}
