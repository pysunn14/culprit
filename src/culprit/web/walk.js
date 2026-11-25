// The player's walk across the board in the investigation: the rooms it passes through and the
// points it turns at. Where the piece walks is staging, not a ruling, so the screen works it out
// from the board the server sends. These are pure functions of that geometry (no DOM), so a script
// can check every route.
//
// The walk keeps to the floor plan. It goes from room to room only through openings people pass,
// takes the fewest of them, and moves only across or down the board, never on a slant. A door is
// crossed square to its wall, through its middle. Rooms are rectangles, so a straight run between
// two points of one room never leaves it, and every turn below is made at such a point. The same
// board and the same two points always give the same walk.

// The kinds people pass through, as PASSABLE in board.py says. Locks do not stop the walk: the
// engine ignores them too when it asks that every room be reachable, and a room whose only way in
// is locked (a cellar) would otherwise be out of the piece's reach.
const PASSABLE_KINDS = new Set(["door", "stairs"]);

// The openings to pass from room `from` to room `to`, as few as there can be: a breadth-first
// search over the rooms that tries each room's openings in board order, so of equally short routes
// the same one is always taken. Each step names the opening, the room it leaves and the room it
// enters. Null when no route joins the two rooms.
function roomRoute(board, from, to) {
  const came = new Map([[from, null]]);
  const queue = [from];
  while (queue.length && !came.has(to)) {
    const room = queue.shift();
    for (const opening of board.openings) {
      if (!PASSABLE_KINDS.has(opening.kind) || !opening.rooms.includes(room)) continue;
      const next = opening.rooms[0] === room ? opening.rooms[1] : opening.rooms[0];
      if (came.has(next)) continue;
      came.set(next, { opening, from: room, to: next });
      queue.push(next);
    }
  }
  if (!came.has(to)) return null;
  const steps = [];
  for (let step = came.get(to); step; step = came.get(step.from)) steps.unshift(step);
  return steps;
}

// The turns from p to q inside `room`, ending with q. `inAxis` is the axis p was entered along
// through a door and `outAxis` the axis q is left along into a door ("x" across a wall that runs
// down the board, "y" across one that runs along it); either is null where there is no door. The
// first run follows inAxis and the last follows outAxis, so a door is met square on. When both are
// the same axis the piece crosses over on the room's middle line; otherwise it turns once, where it
// lines up with q. Each turn takes one coordinate from p and one from q or the room's middle, so it
// lies inside the room.
function turns(room, p, inAxis, q, outAxis) {
  if (outAxis && outAxis === inAxis) {
    if (outAxis === "x") {
      const mid = room.x + room.w / 2;
      return [{ x: mid, y: p.y }, { x: mid, y: q.y }, q];
    }
    const mid = room.y + room.h / 2;
    return [{ x: p.x, y: mid }, { x: q.x, y: mid }, q];
  }
  const first = outAxis ? (outAxis === "x" ? "y" : "x") : inAxis || "x";
  return [first === "x" ? { x: q.x, y: p.y } : { x: p.x, y: q.y }, q];
}

// Drops repeated points and the points a straight run passes through, so each point left is a turn.
// A point reached by the stairs always stays: the piece does not walk to it.
function straighten(points) {
  const onRun = (a, b, c) => (a.x === b.x && b.x === c.x && (b.y - a.y) * (c.y - b.y) >= 0) ||
    (a.y === b.y && b.y === c.y && (b.x - a.x) * (c.x - b.x) >= 0);
  const out = [];
  for (const p of points) {
    const last = out[out.length - 1];
    if (last && !p.stairs && last.x === p.x && last.y === p.y) continue;
    const prev = out[out.length - 2];
    if (prev && !p.stairs && !last.stairs && onRun(prev, last, p)) out.pop();
    out.push(p);
  }
  return out;
}

// The points the piece passes walking from `from` to `to` ({room, x, y} in board squares, each
// point inside its room), starting with `from` and ending with `to`. An opening with no segment on
// a wall is drawn as a flight of stairs in both its rooms, which need not touch (board.js): the
// piece walks to the flight in one room and comes out at the flight in the other, the point marked
// `stairs`. `stairsAt(room)` says where a room's flight is drawn. Null when no route joins the rooms.
function walkPath(board, from, to, stairsAt) {
  const route = roomRoute(board, from.room, to.room);
  if (!route) return null;
  const room = (id) => board.rooms.find((r) => r.id === id);
  const points = [{ x: from.x, y: from.y }];
  let at = points[0], axis = null;
  for (const step of route) {
    if (step.opening.segment) {
      const [[x1, y1], [x2, y2]] = step.opening.segment;
      const door = { x: (x1 + x2) / 2, y: (y1 + y2) / 2 };
      const across = x1 === x2 ? "x" : "y";
      points.push(...turns(room(step.from), at, axis, door, across));
      at = door;
      axis = across;
    } else {
      const down = stairsAt(room(step.from)), up = stairsAt(room(step.to));
      points.push(...turns(room(step.from), at, axis, { x: down.x, y: down.y }, null), { x: up.x, y: up.y, stairs: true });
      at = { x: up.x, y: up.y };
      axis = null;
    }
  }
  points.push(...turns(room(to.room), at, axis, { x: to.x, y: to.y }, null));
  return straighten(points);
}
