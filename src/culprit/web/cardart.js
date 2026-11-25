// Dot art printed on the cards (cards.js): the emblems on the backs, a picture per round, the board
// slices of the scenario and the places, and the pictures of a record and of a miss. Everything is drawn
// with Dots (pixel.js) and registered in SPR, so sprite(name) outlines and inlines it.
const CARD_OL = "#140a10";
const GOLD = "#f2c14e", GOLD_HI = "#ffe28a", GOLD_SD = "#b07f22";
const PAPER = "#f4ead6", PAPER_SD = "#d6c4a2", CREAM = "#fff3dc";

// ---- emblems on the backs ---------------------------------------------------------------------
function envelope() {
  return new Dots(22, 15).rect(0, 0, 22, 15, PAPER).rect(0, 14, 22, 1, PAPER_SD).rect(0, 0, 22, 1, "#fffaf0")
    .seg(0.5, 0.5, 10.5, 8.5, 0.6, "#b39467").seg(21.5, 0.5, 11.5, 8.5, 0.6, "#b39467")
    .disc(11, 9.5, 3.4, "#a8203a").disc(11, 9.5, 2.2, "#d63a4f").px(10, 8, "#ff8a9a");
}

function mask() {
  return Dots.rows(["..mmmmmmmmmmmm..", ".mhhhmmmmmmmmmm.", "mhhmmmmmmmmmmmmm", "mmmmmmmmmmmmmmmm", "mmkkkkmmmmkkkkmm",
    "mkkkkkkmmkkkkkkm", "mmkkkkmmmmkkkkmm", "mmmmmmmmmmmmmmmm", "mppmmmmssmmmmppm", ".mmmmmmmmmmmmmm.", ".mmkmmmmmmmmkmm.",
    "..mmkkkkkkkkmm..", "...mmmmmmmmmm...", ".....mmmmmm.....", "......ssss......"],
  { m: PAPER, h: "#fffaf0", k: CARD_OL, s: PAPER_SD, p: "#f59ab0" });
}

function magnifier() {
  return new Dots(21, 21).seg(13.5, 13.5, 19.5, 19.5, 1.9, "#6e4424").seg(13.5, 13.5, 19, 19, 0.8, "#a8703a")
    .disc(8, 8, 7.6, GOLD).ring(8, 8, 6.6, 7.6, GOLD_SD).disc(8, 8, 5.3, "#a8d8f0").ring(8, 8, 3.6, 5.3, "#8cc4e4")
    .rect(5, 4, 2, 1, "#ffffff").rect(4, 5, 1, 2, "#ffffff");
}

function hourglass() {
  const s = new Dots(14, 20);
  const half = (y) => 0.6 + (4.6 * Math.abs(y + 0.5 - 10)) / 8;
  for (let y = 2; y < 18; y++) for (let x = 0; x < 14; x++) if (Math.abs(x + 0.5 - 7) <= half(y)) s.px(x, y, "#cfe0ec");
  for (let y = 3; y < 8; y++) for (let x = 0; x < 14; x++) if (Math.abs(x + 0.5 - 7) <= half(y) - 0.7) s.px(x, y, GOLD);
  s.rect(6, 8, 2, 7, GOLD);
  for (let y = 14; y < 18; y++) {
    for (let x = 0; x < 14; x++) if (Math.abs(x + 0.5 - 7) <= Math.min((y - 13) * 1.4, half(y) - 0.5)) s.px(x, y, GOLD);
  }
  return s.rect(0, 0, 14, 2, "#c98a3c").rect(0, 0, 14, 1, "#eab866").rect(0, 18, 14, 2, "#c98a3c").rect(0, 18, 14, 1, "#eab866")
    .rect(1, 2, 1, 16, "#8a5a2a").rect(12, 2, 1, 16, "#8a5a2a");
}

// A gold medallion n dots across, filled with a colour, an outlined emblem in the middle.
function medallion(n, fill, emblem) {
  const c = n / 2;
  const s = new Dots(n, n).disc(c, c, c, GOLD).ring(c, c, c - 1, c, GOLD_SD)
    .where((x, y) => { const d = (x - c) ** 2 + (y - c) ** 2; return d <= c * c && x + y < n * 0.62 && d > (c - 1.2) ** 2; }, GOLD_HI)
    .disc(c, c, c - 2.4, fill);
  return s.blit(emblem.outlined(), Math.floor((n - emblem.w - 2) / 2), Math.floor((n - emblem.h - 2) / 2));
}

const CORNER = Dots.rows(["gggg", "g...", "g.g.", "g..."], { g: GOLD });

// ---- round pictures ---------------------------------------------------------------------------------
// The time of the night: a stopwatch.
function clock() {
  return new Dots(19, 19).disc(9.5, 9.5, 9.5, GOLD).ring(9.5, 9.5, 8.4, 9.5, GOLD_SD).disc(9.5, 9.5, 7.6, CREAM)
    .px(9, 3, "#5d4a48").px(15, 9, "#5d4a48").px(9, 15, "#5d4a48").px(3, 9, "#5d4a48")
    .rect(9, 4, 1, 6, "#2a1520").rect(9, 9, 4, 1, "#2a1520").px(9, 9, "#e2414b");
}

// A speech bubble with a mark: "!" for pressing someone, "?" for an open question.
function bubble(mark) {
  const s = new Dots(20, 17).rect(1, 0, 18, 12, CREAM).rect(0, 1, 20, 10, CREAM).poly([[4, 11], [10, 11], [2, 16.5]], CREAM);
  if (mark === "!") return s.rect(9, 2, 2, 5, "#e2414b").rect(9, 8, 2, 2, "#e2414b");
  return s.rect(8, 2, 4, 1, "#e2414b").rect(7, 3, 2, 1, "#e2414b").rect(11, 3, 2, 2, "#e2414b").rect(10, 5, 2, 1, "#e2414b")
    .rect(9, 6, 2, 1, "#e2414b").rect(9, 8, 2, 2, "#e2414b");
}

function surround() {
  const pawn = Dots.rows(["..ww..", ".wwww.", ".wwww.", "..ww..", ".wwww.", "..ww..", ".wwww.", "wwwwww"], { w: "#e0a860" });
  const a = "#ff6f9a";
  return new Dots(23, 23).blit(pawn, 8, 8)
    .rect(11, 0, 1, 3, a).poly([[9, 3], [14, 3], [11.5, 5.6]], a).rect(11, 20, 1, 3, a).poly([[9, 20], [14, 20], [11.5, 17.4]], a)
    .rect(0, 11, 3, 1, a).poly([[3, 9], [3, 14], [5.6, 11.5]], a).rect(20, 11, 3, 1, a).poly([[20, 9], [20, 14], [17.4, 11.5]], a);
}

function lamp() {
  const s = new Dots(19, 21).rect(9, 0, 1, 4, "#9aa7bd").poly([[6, 4], [13, 4], [17.5, 10], [1.5, 10]], "#4f9a5f")
    .poly([[6, 4], [9, 4], [5, 10], [1.5, 10]], "#6fc07f").rect(7, 10, 5, 2, GOLD_HI);
  for (const [x0, dx] of [[4, -1], [9, 0], [14, 1]]) for (let k = 0; k < 3; k++) s.px(Math.trunc(x0 + dx * k * 1.6), 14 + k * 2, GOLD_HI);
  return s;
}

function pointing() {
  return Dots.rows(["....hh......", "...hhhH.....", "...hhhH.....", "...hhhH.....", "...hhhH.....", "...hhhHhhH..", "...hhhHhhHhH",
    ".hhhhhHhhHhH", "hhhhhhHhhHhH", "hhhhhhhhhhhH", ".hhhhhhhhhhH", "..hhhhhhhhH.", "..hhhhhhhhH.", "..cccccccCc.", "..ccccccccc.",
    "..CCCCCCCCC."], { h: "#ffd9b8", H: "#e8a87c", c: "#3b5fb0", C: "#24407e" });
}

const ROUND_ART = { what: () => bubble("?"), alibi: clock, press: () => bubble("!"), close_in: surround, interrogation: lamp, verdict: pointing };

function pip(on) {
  const s = new Dots(5, 5).disc(2.5, 2.5, 2.6, on ? GOLD : "#134943");
  return on ? s.px(1, 1, GOLD_HI) : s;
}

// A slice of the board, two dots to a square, `cols` x `rows` squares around one room, which is lit.
const MAP_FLOOR = { room: "#4a3830", corridor: "#524137", outdoor: "#2c4533", underground: "#332f36" };

function boardSlice(board, roomId, cols, rows) {
  const room = board.rooms.find((r) => r.id === roomId);
  const clamp = (c, n, size) => Math.min(Math.max(0, Math.round(c - n / 2)), Math.max(0, size - n));
  const left = clamp(room.x + room.w / 2, cols, board.width), top = clamp(room.y + room.h / 2, rows, board.height);
  const s = new Dots(Math.min(cols, board.width) * 2, Math.min(rows, board.height) * 2);
  for (const r of board.rooms) {
    const x = (r.x - left) * 2, y = (r.y - top) * 2;
    s.rect(x, y, r.w * 2, r.h * 2, "#2a1e1a").rect(x + 1, y + 1, r.w * 2 - 2, r.h * 2 - 2, r.id === roomId ? GOLD : MAP_FLOOR[r.kind]);
  }
  return s.outlined();
}

// An empty card's place: a dashed outline.
function dashedCard(w, h, c) {
  const s = new Dots(w, h);
  for (let x = 0; x < w; x++) if (Math.floor(x / 2) % 2 === 0) s.px(x, 0, c).px(x, h - 1, c);
  for (let y = 0; y < h; y++) if (Math.floor(y / 2) % 2 === 0) s.px(0, y, c).px(w - 1, y, c);
  return s;
}

// What a record says: a speech bubble with lines of writing, beside the speaker's face.
function recordBubble() {
  const s = new Dots(30, 19).rect(4, 0, 26, 15, CREAM).rect(3, 1, 28, 13, CREAM).poly([[4, 8], [4, 13], [0, 15]], CREAM);
  for (const [y, w] of [[4, 20], [7, 22], [10, 13]]) s.rect(7, y, w, 1, "#b8364a");
  return s;
}

// The emblem on each type's back, on a medallion of the type's colour.
const BACK_EMBLEM = { scn: [envelope, "#5a1622"], role: [mask, "#3a2360"], ev: [magnifier, "#45301c"],
  round: [hourglass, "#134943"] };

// Everything drawn once; pictures that depend on the state (board slices, pips) are drawn per card.
Object.assign(SPR, {
  corner: { dots: CORNER },
  "miss-slot": { dots: dashedCard(24, 34, "#8d847c"), bare: true },
  "record-bubble": { dots: recordBubble() },
  "pip-on": { dots: pip(true) },
  "pip-off": { dots: pip(false) },
});
for (const [name, [emblem, fill]] of Object.entries(BACK_EMBLEM)) SPR[`back-${name}`] = { dots: medallion(36, fill, emblem()) };
for (const [phase, draw] of Object.entries(ROUND_ART)) SPR[`round-${phase}`] = { dots: medallion(30, "#134943", draw()) };

// The backs' patterns, one tile each, as CSS images (cards.css sizes them in dots).
const BACK_TILES = {
  scn: [["...g....", "..d.d...", ".d...d..", "d.....d.", ".d...d..", "..d.d...", "...g....", "........"],
    { ".": "#7a2531", d: "#651d27", g: "#d9a441" }],
  role: [["...dd...", "..dddd..", ".dddddd.", "dddddddd", ".dddddd.", "..dddd..", "...dd...", "........"], { ".": "#5b3a8e", d: "#4a2e78" }],
  ev: [["........", ".dd.....", ".dd.....", "........", "........", ".....dd.", ".....dd.", "........"], { ".": "#6e4a2c", d: "#5c3d23" }],
  round: [["d......d", ".d....d.", "..d..d..", "...dd...", "........", "........"], { ".": "#1f7068", d: "#1a5f58" }],
};
for (const [name, [rows, pal]] of Object.entries(BACK_TILES)) {
  const { ".": ground, ...ink } = pal;
  const tile = Dots.rows(rows, ink);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${tile.w}" height="${tile.h}" viewBox="0 0 ${tile.w} ${tile.h}" ` +
    `shape-rendering="crispEdges"><rect width="${tile.w}" height="${tile.h}" fill="${ground}"/>${dotPaths(tile)}</svg>`;
  document.documentElement.style.setProperty(`--tile-${name}`, `url("data:image/svg+xml,${encodeURIComponent(svg)}")`);
  document.documentElement.style.setProperty(`--tile-${name}-w`, tile.w);
  document.documentElement.style.setProperty(`--tile-${name}-h`, tile.h);
}
