// The board as a dot floor plan drawn from the geometry the server computes (room rectangles,
// opening segments): 8 dots to a board square, two-dot walls. No layout logic lives here, so the
// drawing cannot drift from the rules. Room names are HTML laid over the drawing, so they are set
// in the dot font at its own grid size instead of being scaled with the board.
const CELL = 8;
// Floors go to rooms by kind; rooms of one kind take turns through their list so neighbours differ.
const FLOORS = { room: ["wood", "carpet", "chk", "dark", "tile", "marble", "crate"], corridor: ["hallway"],
  outdoor: ["grass"], underground: ["stone"] };

// Shared once per page: several boards can be in the DOM at a time, and a pattern inside a hidden
// board would stop painting for the others if every board carried its own copy.
const BOARD_DEFS = `
  <pattern id="b-chk" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#473c32"/><rect width="4" height="4" fill="#52463a"/><rect x="4" y="4" width="4" height="4" fill="#52463a"/></pattern>
  <pattern id="b-wood" width="16" height="8" patternUnits="userSpaceOnUse"><rect width="16" height="8" fill="#4a332a"/><rect y="3" width="16" height="1" fill="#3b2720"/><rect y="7" width="16" height="1" fill="#3b2720"/><rect x="5" width="1" height="3" fill="#3b2720"/><rect x="13" y="4" width="1" height="3" fill="#3b2720"/><rect x="1" y="1" width="2" height="1" fill="#573d32"/></pattern>
  <pattern id="b-dark" width="16" height="8" patternUnits="userSpaceOnUse"><rect width="16" height="8" fill="#3e2b27"/><rect y="3" width="16" height="1" fill="#30201d"/><rect y="7" width="16" height="1" fill="#30201d"/><rect x="9" width="1" height="3" fill="#30201d"/><rect x="3" y="4" width="1" height="3" fill="#30201d"/></pattern>
  <pattern id="b-grass" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#2a4130"/><rect x="1" y="1" width="1" height="1" fill="#36523d"/><rect x="5" y="3" width="1" height="1" fill="#36523d"/><rect x="2" y="6" width="1" height="1" fill="#213426"/><rect x="6" y="6" width="1" height="1" fill="#36523d"/></pattern>
  <pattern id="b-tile" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#31493c"/><rect width="8" height="1" fill="#263b30"/><rect width="1" height="8" fill="#263b30"/><rect x="3" y="3" width="2" height="2" fill="#3c5748"/></pattern>
  <pattern id="b-carpet" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#532734"/><rect x="3" y="1" width="2" height="1" fill="#693444"/><rect x="2" y="2" width="4" height="1" fill="#693444"/><rect x="3" y="3" width="2" height="1" fill="#693444"/></pattern>
  <pattern id="b-hallway" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#4d3c33"/><rect width="8" height="1" fill="#3e3028"/></pattern>
  <pattern id="b-stone" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#2f2c32"/><rect y="3" width="8" height="1" fill="#242127"/><rect y="7" width="8" height="1" fill="#242127"/><rect x="3" width="1" height="3" fill="#242127"/><rect x="7" y="4" width="1" height="3" fill="#242127"/><rect x="1" y="1" width="1" height="1" fill="#3a363e"/></pattern>
  <pattern id="b-crate" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#3d332a"/><rect y="7" width="8" height="1" fill="#2f2720"/><rect x="7" width="1" height="8" fill="#2f2720"/></pattern>
  <pattern id="b-marble" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#44363e"/><rect width="4" height="4" fill="#382c33"/><rect x="4" y="4" width="4" height="4" fill="#382c33"/></pattern>
  <pattern id="b-void" width="4" height="4" patternUnits="userSpaceOnUse"><rect width="4" height="4" fill="#1a1116"/><rect width="1" height="1" fill="#261920"/><rect x="2" y="2" width="1" height="1" fill="#261920"/></pattern>
  <pattern id="b-grid" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="1" fill="#000" fill-opacity=".08"/><rect width="1" height="8" fill="#000" fill-opacity=".08"/></pattern>`;
document.body.insertAdjacentHTML("afterbegin",
  `<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>${BOARD_DEFS}</defs></svg>`);

// Low-contrast printed board-game icons on standard rooms (native 1px board dots, guarded inside walls).
const ROOM_STAMPS = {
  garden: [
    [6, 14, 10, 8], [8, 12, 6, 2], [10, 22, 2, 5],
    [26, 52, 12, 10], [28, 50, 8, 2], [31, 62, 2, 4],
    [16, 92, 12, 8], [18, 90, 8, 2], [20, 94, 4, 4],
  ],
  greenhouse: [
    [10, 14, 1, 22], [24, 14, 1, 22], [38, 14, 1, 22], [52, 14, 1, 22],
    [8, 24, 52, 1], [26, 28, 6, 4], [28, 26, 2, 8], [36, 28, 6, 4], [38, 26, 2, 8],
  ],
  music_room: [
    [40, 14, 18, 10], [42, 24, 12, 6], [44, 30, 8, 4], [36, 18, 4, 8], [42, 35, 6, 3],
  ],
  study: [
    [14, 10, 10, 4], [26, 10, 12, 4], [40, 10, 10, 4], [22, 24, 24, 10], [30, 20, 8, 3],
  ],
  gallery: [
    [10, 10, 204, 1], [10, 16, 204, 1],
    [68, 4, 8, 2], [108, 4, 8, 2], [148, 4, 8, 2], [188, 4, 8, 2],
  ],
  kitchen: [
    [8, 16, 24, 6], [11, 23, 5, 2], [22, 23, 5, 2], [38, 11, 16, 12],
  ],
  pantry: [
    [10, 10, 8, 3], [10, 14, 8, 3], [20, 10, 8, 3], [20, 14, 8, 3], [30, 10, 8, 3], [30, 14, 8, 3],
  ],
  hall: [
    [22, 22, 44, 14],
    [26, 17, 4, 3], [36, 17, 4, 3], [46, 17, 4, 3], [56, 17, 4, 3],
    [26, 38, 4, 3], [36, 38, 4, 3], [46, 38, 4, 3], [56, 38, 4, 3],
  ],
  parlor: [
    [24, 24, 18, 10], [24, 16, 18, 5], [45, 22, 5, 14], [24, 37, 18, 5],
  ],
  entrance: [
    [10, 14, 20, 2], [10, 22, 20, 2], [12, 18, 16, 2],
  ],
  cellar: [
    [10, 12, 8, 4], [10, 17, 8, 4], [20, 12, 8, 4], [20, 17, 8, 4], [30, 12, 8, 4], [30, 17, 8, 4],
  ],
};

function boardEsc(text) {
  return String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}

function floorOf(board, room) {
  const list = FLOORS[room.kind] || FLOORS.room;
  return list[board.rooms.filter((r) => r.kind === room.kind).indexOf(room) % list.length];
}

const pct = (v, total) => `${(v / total) * 100}%`;

// The board, with the crime scene marked when one is given. Returns the HTML of a box that keeps
// the board's aspect ratio; callers size it by width.
function renderBoard(board, crimeRoom = null, { highlightedRoom = null, crop = null } = {}) {
  const W = board.width * CELL, H = board.height * CELL;
  const rooms = Object.fromEntries(board.rooms.map((r) => [r.id, r]));
  const s = [`<rect width="${W}" height="${H}" fill="url(#b-void)"/>`];
  for (const r of board.rooms) {
    const x = r.x * CELL, y = r.y * CELL, w = r.w * CELL, h = r.h * CELL;
    const fill = r.id === highlightedRoom ? "#e9b949" : `url(#b-${floorOf(board, r)})`;
    s.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}"/>` +
      `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="url(#b-grid)"/>`);
    const stamps = !crop && r.id !== highlightedRoom && w >= 32 && h >= 24 ? ROOM_STAMPS[r.id] : null;
    if (stamps) {
      const rects = stamps
        .filter(([sx, sy, sw, sh]) => sx >= 3 && sy >= 3 && sx + sw <= w - 3 && sy + sh <= h - 3)
        .map(([sx, sy, sw, sh]) => `<rect x="${x + sx}" y="${y + sy}" width="${sw}" height="${sh}"/>`)
        .join("");
      if (rects) s.push(`<g opacity=".15" fill="#ffebc3">${rects}</g>`);
    }
  }
  for (const r of board.rooms) {
    const x = r.x * CELL, y = r.y * CELL, w = r.w * CELL, h = r.h * CELL;
    s.push(`<rect x="${x + 2}" y="${y + 2}" width="${w - 4}" height="2" fill="#000" fill-opacity=".18"/>` +
      `<rect x="${x + 2}" y="${y + 2}" width="2" height="${h - 4}" fill="#000" fill-opacity=".18"/>` +
      `<rect x="${x}" y="${y}" width="${w}" height="2" fill="#120a0e"/><rect x="${x}" y="${y + h - 2}" width="${w}" height="2" fill="#120a0e"/>` +
      `<rect x="${x}" y="${y}" width="2" height="${h}" fill="#120a0e"/><rect x="${x + w - 2}" y="${y}" width="2" height="${h}" fill="#120a0e"/>` +
      `<rect x="${x + 2}" y="${y + 2}" width="${w - 4}" height="1" fill="#d4a457" fill-opacity=".16"/>`);
    if (r.id === crimeRoom) {
      s.push(`<rect x="${x + 3.5}" y="${y + 3.5}" width="${w - 7}" height="${h - 7}" fill="none" stroke="#ff4d63" stroke-width="1" stroke-dasharray="3 2"/>`);
    }
  }
  const stairs = spriteRects("stairs");
  for (const o of board.openings) {
    if (o.segment) continue;
    if (o.rooms.length === 2) {
      const a = stairsSpot(rooms[o.rooms[0]]), b = stairsSpot(rooms[o.rooms[1]]);
      s.push(`<line class="stair-link" x1="${a.x * CELL}" y1="${a.y * CELL}" x2="${b.x * CELL}" y2="${b.y * CELL}" ` +
        `stroke="#e6b85c" stroke-width="1" stroke-dasharray="2 2" stroke-opacity=".85"/>`);
    }
  }
  for (const o of board.openings) {
    if (!o.segment) { // stairs: a flight drawn in the corner of both rooms
      for (const id of o.rooms) {
        const at = stairsSpot(rooms[id]);
        s.push(`<g transform="translate(${at.x * CELL - stairs.W / 2} ${at.y * CELL - stairs.H / 2})">${stairs.rects}</g>`);
      }
      continue;
    }
    const [[x1, y1], [x2, y2]] = o.segment.map(([x, y]) => [x * CELL, y * CELL]);
    const vertical = x1 === x2;
    const len = Math.max(Math.abs(x2 - x1), Math.abs(y2 - y1));
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const span = (along, across, fill) => {
      const [w, h] = vertical ? [across, along] : [along, across];
      return `<rect x="${mx - w / 2}" y="${my - h / 2}" width="${w}" height="${h}" fill="${fill}"/>`;
    };
    if (o.kind === "window") s.push(span(len - 4, 4, "#7db8de") + span(len - 4, 1, "#eef8ff"));
    else if (o.kind === "vent") s.push(span(4, 4, "#a59b90") + span(2, 4, "#3a3430"));
    else {
      s.push(span(len - 2, 4, "#e6b85c"));
      if (o.locked) s.push(span(2, 2, "#e2364f"));
    }
  }
  if (!crop) {
    s.push(`<rect class="board-crease" x="${W / 2 - 1}" y="0" width="1" height="${H}" fill="#000" fill-opacity=".34"/>` +
      `<rect x="${W / 2}" y="0" width="1" height="${H}" fill="#ffe8b9" fill-opacity=".10"/>`);
  }
  // The crime scene's name takes the colour of its dashed border; the legend names the mark.
  const names = crop ? "" : board.rooms.map((r) => `<span class="room-name${r.id === crimeRoom ? " crime" : ""}" data-room="${r.id}" ` +
    `style="left:${pct(r.x * CELL + 4, W)}; top:${pct(r.y * CELL + 4, H)}; max-width:${pct(r.w * CELL - 6, W)}">` +
    `${boardEsc(r.name)}</span>`).join("");
  const [left, top, width, height] = crop ? crop.map((n) => n * CELL) : [0, 0, W, H];
  return `<div class="dotboard" style="aspect-ratio:${width} / ${height}" role="img" aria-label="${boardEsc(board.name)}">` +
    `<svg viewBox="${left} ${top} ${width} ${height}" preserveAspectRatio="none" shape-rendering="crispEdges">${s.join("")}</svg>${names}</div>`;
}

function evidenceMap(board, { room, people }) {
  const target = board.rooms.find((r) => r.id === room);
  const left = Math.max(0, target.x - 2), top = Math.max(0, target.y - 2);
  const width = Math.min(board.width, target.x + target.w + 2) - left;
  const height = Math.min(board.height, target.y + target.h + 2) - top;
  const x = (target.x + target.w / 2 - left) / width, y = (target.y + target.h / 2 - top) / height;
  const tokens = people.map((id) => chipOf(id, 16)).join("");
  return `<figure class="evidence-map" style="--board-aspect:${width / height}">` +
    `<div class="pin-board">${renderBoard(board, null, { highlightedRoom: room, crop: [left, top, width, height] })}` +
    `<div class="pin-people" style="--pin-x:${pct(x, 1)};--pin-y:${pct(y, 1)}">${tokens}</div></div>` +
    `<figcaption>${esc(target.name)}</figcaption></figure>`;
}

// Where a room's flight of stairs is drawn, as the flight's middle in board squares: in the room's
// bottom-right corner, clear of the walls. The investigation's piece takes the stairs there.
function stairsSpot(room) {
  const { W, H } = spriteRects("stairs");
  return { x: room.x + room.w - (W / 2 + 2) / CELL, y: room.y + room.h - (H / 2 + 2) / CELL };
}

// Where a room's card pile lies, as fractions of the board: the room's middle, a little low to keep
// clear of the name in the room's top-left corner. A name that is still in the way once drawn moves
// the pile (clearRoomNames).
function boardSpot(board, roomId) {
  const r = board.rooms.find((room) => room.id === roomId);
  return { x: (r.x + r.w / 2) / board.width, y: (r.y + r.h * 0.58) / board.height };
}

// Moves each drawn pile (`.spot[data-room]` inside `wrap`) off its room's name, keeping it inside
// the room: of where it lies, beside the name, under the name and the room's far corner, the place
// that covers the least of the name wins. Names are set in the dot font at a fixed size, so whether
// they collide depends on how large the board is drawn and can only be checked after layout.
function clearRoomNames(wrap, board) {
  const box = wrap.getBoundingClientRect();
  const gap = 4;
  const covered = (a, b) => Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) *
    Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
  for (const spot of wrap.querySelectorAll(".spot[data-room]")) {
    const r = board.rooms.find((room) => room.id === spot.dataset.room);
    const name = wrap.querySelector(`.room-name[data-room="${r.id}"]`).getBoundingClientRect();
    const pile = spot.getBoundingClientRect();
    const w = pile.width, h = pile.height;
    const room = { left: box.left + (r.x / board.width) * box.width + gap, right: box.left + ((r.x + r.w) / board.width) * box.width - gap,
      top: box.top + (r.y / board.height) * box.height + gap, bottom: box.top + ((r.y + r.h) / board.height) * box.height - gap };
    const inRoom = ([x, y]) => [Math.min(Math.max(x, room.left + w / 2), room.right - w / 2), Math.min(Math.max(y, room.top + h / 2), room.bottom - h / 2)];
    const area = ([x, y]) => covered({ left: x - w / 2, right: x + w / 2, top: y - h / 2, bottom: y + h / 2 }, name);
    const x0 = pile.left + w / 2, y0 = pile.top + h / 2;
    const [x, y] = [[x0, y0], [name.right + gap + w / 2, y0], [x0, name.bottom + gap + h / 2], [room.right, room.bottom]]
      .map(inRoom).reduce((best, at) => (area(at) < area(best) ? at : best));
    spot.style.left = pct(x - box.left, box.width);
    spot.style.top = pct(y - box.top, box.height);
  }
}

// Tokens heaped over a room (people's chips, things' icons): the room's box on the board, which seatCrowds keeps off
// the room's name. The notebook's map (whereabouts.js) and the aid beside the dialogue box (aid.js) both lay them.
function crowdHtml(board, roomId, tokens) {
  const r = board.rooms.find((room) => room.id === roomId);
  return `<div class="crowd" data-room="${r.id}" style="left:${pct(r.x, board.width)}; top:${pct(r.y, board.height)}; ` +
    `width:${pct(r.w, board.width)}; height:${pct(r.h, board.height)}">${tokens.join("")}</div>`;
}

// Tokens take a dot that suits the board's squares as drawn, as the investigation's piles do (investigation.js), but
// never more than `most`.
function fitBoardDot(wrap, board, most) {
  const square = wrap.getBoundingClientRect().width / board.width;
  wrap.style.setProperty("--dot", `${Math.max(1, Math.min(Math.floor(square / 8), most))}px`);
}

// A heap sits under its room's name, or beside it when the room is too low for that.
function seatCrowds(wrap) {
  for (const crowd of wrap.querySelectorAll(".crowd")) {
    const name = wrap.querySelector(`.room-name[data-room="${crowd.dataset.room}"]`).getBoundingClientRect();
    const room = crowd.getBoundingClientRect();
    const tall = Math.max(...[...crowd.children].map((t) => t.offsetHeight));
    if (room.bottom - name.bottom >= tall) crowd.style.paddingTop = `${name.bottom - room.top}px`;
    else crowd.style.paddingLeft = `${name.right - room.left}px`;
  }
}

function boardLegend() {
  return `<div class="legend"><span><i class="lg door"></i>문</span><span><i class="lg locked"></i>잠긴 문</span>` +
    `<span><i class="lg window"></i>창문</span><span><i class="lg vent"></i>환풍구</span>` +
    `<span>${sprite("stairs")}계단</span><span><i class="lg crime"></i>사건 현장</span></div>`;
}
