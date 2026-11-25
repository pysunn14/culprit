// The aid beside the dialogue box (aids.py): while the cast talk, a line that brings up a room, someone or something in
// a room at a time, a thing or the way between two rooms for the first time puts it on a small board, so the player need
// not picture the board while the talk goes through it. The engine works out what each line shows (`line.aid`) and
// this file only draws it: the rooms it names lit and named (the others dimmed and nameless), the way it speaks of drawn
// through the doors, people as their chips and things as their icons in their rooms with the times, and the things'
// card pictures beside the board. What comes up with this very line (`aid.new`) blinks; the rest stays lit.
// A line with `aid` draws it from then on and a null takes it down; a line without leaves it as it is. The end of a talk
// takes it down (talk.js playLines), so a skip takes it down too. What it drew it reports to the engine (/api/shown),
// which from then on no longer hands it out as new; a talk passed over unseen reports nothing, so its news comes again.
let aidReports = [];
let aidUp = null; // the picture standing, drawn again when the screen changes size
// Where the whole board would be drawn with squares smaller than this (a phone), the aid closes in on the rooms it is
// about until a square is this big, so that a room four squares wide holds a name of three letters.
const AID_SQUARE_PX = 13;

// Called as a line is put up.
function sayAid(line) {
  if (!("aid" in line)) return;
  if (!line.aid) return hideAid();
  drawAid(line.aid);
  aidReports.push(reportAid(line.aid.new));
}

async function reportAid(marks) {
  try {
    const res = await fetch("/api/shown", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ marks }) });
    if (!res.ok) console.warn("the engine refused what the aid drew", marks, await res.text());
  } catch (e) {
    console.warn("the aid could not tell the engine what it drew", marks, e);
  }
}

function hideAid() {
  aidUp = null;
  $("#aid").hidden = true;
  $("#stage").classList.remove("aiding");
}

// The talk is over: the aid goes, and what comes next waits until the engine has heard what it drew, so it is worked
// out knowing that.
async function endAid() {
  hideAid();
  const sent = aidReports;
  aidReports = [];
  await Promise.all(sent);
}

// A room's box in the board's drawing units (board.js CELL dots to a square).
function roomBox(r) {
  return `x="${r.x * CELL}" y="${r.y * CELL}" width="${r.w * CELL}" height="${r.h * CELL}"`;
}

// The way as a line on the board: from the middle of the first room through each door (or each room's flight of
// stairs) and the middle of every room on it, to the middle of the last.
function wayPoints(board, path) {
  const rooms = Object.fromEntries(board.rooms.map((r) => [r.id, r]));
  const openings = Object.fromEntries(board.openings.map((o) => [o.id, o]));
  const middle = (r) => [r.x + r.w / 2, r.y + r.h / 2];
  const points = [middle(rooms[path.rooms[0]])];
  path.openings.forEach((id, i) => {
    const o = openings[id];
    const [from, to] = [rooms[path.rooms[i]], rooms[path.rooms[i + 1]]];
    if (o.segment) points.push(o.segment[0].map((v, k) => (v + o.segment[1][k]) / 2));
    else points.push(...[from, to].map((r) => { const s = stairsSpot(r); return [s.x, s.y]; }));
    points.push(middle(to));
  });
  return points.map(([x, y]) => `${x * CELL},${y * CELL}`).join(" ");
}

function drawAid(aid) {
  aidUp = aid;
  const board = state.board;
  const box = $("#aid");
  const fresh = new Set(aid.new);
  const isNew = (key) => (fresh.has(key) ? " new" : "");
  const lit = new Set(aid.rooms.map((r) => r.id));
  const marks = `<svg class="marks" viewBox="0 0 ${board.width * CELL} ${board.height * CELL}" preserveAspectRatio="none" aria-hidden="true">` +
    board.rooms.filter((r) => !lit.has(r.id)).map((r) => `<rect class="shade" ${roomBox(r)}/>`).join("") +
    aid.rooms.map((m) => `<rect class="glow${isNew(m.key)}" ${roomBox(board.rooms.find((r) => r.id === m.id))}/>`).join("") +
    aid.paths.map((p) => `<polyline class="way${isNew(p.key)}" points="${wayPoints(board, p)}"/>`).join("") + `</svg>`;
  const items = Object.fromEntries(aid.items.map((i) => [i.id, i]));
  const token = (stand, icon) => `<span class="token">${icon}<span class="times">` +
    stand.slots.map((s) => `<span class="time${isNew(s.key)}">${slotHtml(s)}</span>`).join("") + `</span></span>`;
  const heaps = {};
  for (const p of aid.people) (heaps[p.room] ||= []).push(token(p, chipOf(p.id, 16)));
  for (const t of aid.things) (heaps[t.room] ||= []).push(token(t, `<span class="px paper thing">${itemIcon(items[t.id], 12)}</span>`));
  const crowds = Object.entries(heaps).map(([room, tokens]) => crowdHtml(board, room, tokens)).join("");
  const pictures = aid.items.map((i) => `<figure class="aid-item${isNew(i.key)}"><span class="px paper art">${itemIcon(i, 24)}</span>` +
    `<figcaption>${esc(i.name)}</figcaption></figure>`).join("");
  // Talk of things alone (the weapon was not this, it was that) needs no board, only their pictures.
  const map = aid.rooms.length ? `<div class="px aid-map" style="--board-aspect:${board.width / board.height}">` +
    `<div class="aid-view"><div class="on-board">${renderBoard(board)}</div></div></div>` : "";
  box.innerHTML = map + (pictures ? `<div class="aid-items">${pictures}</div>` : "");
  box.classList.toggle("with-items", !!(map && pictures));
  box.hidden = false;
  $("#stage").classList.add("aiding");
  if (!map) return;
  const drawn = box.querySelector(".dotboard");
  drawn.querySelector("svg").insertAdjacentHTML("afterend", marks); // over the floors, under the room names
  drawn.querySelectorAll(".room-name").forEach((n) => n.classList.toggle("lit", lit.has(n.dataset.room)));
  const wrap = box.querySelector(".on-board");
  frameBoard(box.querySelector(".aid-view"), wrap, board, [...lit, ...aid.paths.flatMap((p) => p.rooms)]);
  wrap.insertAdjacentHTML("beforeend", crowds);
  fitBoardDot(wrap, board, parseFloat(getComputedStyle(box).getPropertyValue("--dot")));
  seatCrowds(wrap);
}

// Lays the board in the aid's frame (`view`) as big as shows the rooms the aid is about and a square of the board around
// them, no smaller than the whole board fits and no bigger than AID_SQUARE_PX to a square past that, centred on them and
// never leaving a gap at an edge of the frame the board could fill.
function frameBoard(view, wrap, board, roomIds) {
  const W = view.clientWidth, H = view.clientHeight;
  const rooms = board.rooms.filter((r) => roomIds.includes(r.id));
  const x0 = Math.max(0, Math.min(...rooms.map((r) => r.x)) - 1), x1 = Math.min(board.width, Math.max(...rooms.map((r) => r.x + r.w)) + 1);
  const y0 = Math.max(0, Math.min(...rooms.map((r) => r.y)) - 1), y1 = Math.min(board.height, Math.max(...rooms.map((r) => r.y + r.h)) + 1);
  const whole = Math.min(W / board.width, H / board.height);
  const square = Math.min(Math.max(Math.min(W / (x1 - x0), H / (y1 - y0)), whole), Math.max(whole, AID_SQUARE_PX));
  const place = (frame, size, middle) => (size <= frame ? (frame - size) / 2 : Math.min(0, Math.max(frame - size, frame / 2 - middle)));
  wrap.style.width = `${board.width * square}px`;
  wrap.style.left = `${place(W, board.width * square, ((x0 + x1) / 2) * square)}px`;
  wrap.style.top = `${place(H, board.height * square, ((y0 + y1) / 2) * square)}px`;
}

addEventListener("resize", () => { if (aidUp) drawAid(aidUp); });
