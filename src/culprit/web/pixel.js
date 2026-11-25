// Dot art. Everything the game draws itself is in dots of var(--dot) CSS pixels: the frames
// (style.css .px), these sprites, the board (board.js) and the 15px-grid font. Of the pack's pictures,
// item pictures are redrawn here as icons a few dozen dots square. The people's illustrations are not
// AI-made, so they are shown as drawn, never turned into dots; pixel portraits come in dots already and
// keep them hard (hud.js portraitBox).

// Sprites are rect lists in dots, [x, y, w, h, colour key]; a one-dot outline is grown around the
// filled dots when the sprite is drawn.
const AUTO_MARK = [[3, 0, 1, 9, "w"], [4, 1, 1, 7, "w"], [5, 2, 1, 5, "w"], [6, 3, 1, 3, "w"], [7, 4, 1, 1, "w"],
  [0, 10, 2, 2, "w"], [4, 10, 2, 2, "w"], [8, 10, 2, 2, "w"]];
const SPR = {
  lock: { w: 9, h: 11, r: [[2, 0, 5, 1, "g"], [1, 1, 2, 4, "g"], [6, 1, 2, 4, "g"],
    [0, 4, 9, 7, "g"], [0, 4, 9, 1, "h"], [0, 10, 9, 1, "s"], [4, 6, 1, 3, "s"]],
    p: { g: "#bba483", h: "#e6d5b9", s: "#594035" } },
  book: { w: 16, h: 17, r: [[0, 0, 15, 16, "c"], [0, 0, 3, 16, "d"], [3, 0, 12, 1, "h"], [15, 1, 1, 14, "p"], [3, 15, 12, 1, "p"],
    [0, 3, 3, 1, "g"], [0, 12, 3, 1, "g"],
    [7, 3, 4, 1, "g"], [6, 4, 1, 4, "g"], [11, 4, 1, 4, "g"], [7, 8, 4, 1, "g"], [7, 4, 4, 4, "l"], [7, 4, 1, 1, "w"],
    [11, 8, 1, 1, "g"], [12, 9, 1, 1, "g"], [12, 10, 1, 1, "g"], [13, 10, 1, 1, "g"], [13, 11, 1, 1, "g"]],
    p: { c: "#b8364a", d: "#7a1f2e", h: "#dc6075", p: "#f2e6cc", g: "#f2c14e", l: "#8fc8ee", w: "#ffffff" } },
  speaker: { w: 13, h: 12, r: [[1, 4, 3, 4, "w"], [4, 3, 1, 6, "w"], [5, 2, 1, 8, "w"], [6, 1, 1, 10, "w"], [8, 4, 1, 4, "w"],
    [9, 2, 1, 1, "w"], [10, 3, 1, 6, "w"], [9, 9, 1, 1, "w"]], p: { w: "#f4e9d0" } },
  speakerOff: { w: 13, h: 12, r: [[1, 4, 3, 4, "w"], [4, 3, 1, 6, "w"], [5, 2, 1, 8, "w"], [6, 1, 1, 10, "w"],
    [8, 3, 1, 1, "x"], [9, 4, 1, 1, "x"], [10, 5, 1, 2, "x"], [11, 7, 1, 1, "x"], [12, 8, 1, 1, "x"],
    [12, 3, 1, 1, "x"], [11, 4, 1, 1, "x"], [9, 7, 1, 1, "x"], [8, 8, 1, 1, "x"]], p: { w: "#9c8a8e", x: "#ff4d63" } },
  // The portrait switch: a bust, and the same bust dimmed and struck through once the portrait is hidden.
  figure: { w: 13, h: 12, r: [[5, 0, 3, 1, "w"], [4, 1, 5, 4, "w"], [5, 5, 3, 1, "w"], [3, 7, 7, 1, "w"], [2, 8, 9, 4, "w"]],
    p: { w: "#f4e9d0" } },
  figureOff: { w: 13, h: 12, r: [[5, 0, 3, 1, "w"], [4, 1, 5, 4, "w"], [5, 5, 3, 1, "w"], [3, 7, 7, 1, "w"], [2, 8, 9, 4, "w"],
    [0, 0, 2, 1, "x"], [1, 1, 2, 1, "x"], [2, 2, 2, 1, "x"], [3, 3, 2, 1, "x"], [4, 4, 2, 1, "x"], [5, 5, 2, 1, "x"],
    [6, 6, 2, 1, "x"], [7, 7, 2, 1, "x"], [8, 8, 2, 1, "x"], [9, 9, 2, 1, "x"], [10, 10, 2, 1, "x"], [11, 11, 2, 1, "x"]], p: { w: "#9c8a8e", x: "#ff4d63" } },
  // The talk log's button (log.js): a speech bubble with two lines of writing in it, its tail at the lower left.
  talk: { w: 13, h: 11, r: [[1, 0, 11, 1, "w"], [0, 1, 13, 6, "w"], [1, 7, 11, 1, "w"], [2, 8, 3, 1, "w"], [2, 9, 2, 1, "w"], [2, 10, 1, 1, "w"],
    [3, 2, 7, 1, "k"], [3, 5, 5, 1, "k"]], p: { w: "#f4e9d0", k: "#2a1520" } },
  hourglass: { w: 10, h: 14, r: [[0, 0, 10, 2, "b"], [0, 0, 10, 1, "B"], [0, 12, 10, 2, "b"], [0, 2, 1, 10, "d"], [9, 2, 1, 10, "d"],
    [2, 2, 6, 2, "g"], [3, 4, 4, 1, "g"], [4, 5, 2, 3, "g"], [3, 8, 4, 1, "g"], [2, 9, 6, 3, "g"],
    [3, 3, 4, 1, "s"], [4, 4, 2, 1, "s"], [4, 6, 1, 3, "s"], [3, 10, 4, 1, "s"], [2, 11, 6, 1, "s"]],
    p: { b: "#c98a3c", B: "#eab866", d: "#8a5a2a", g: "#cfe0ec", s: "#f2c14e" } },
  pawn: { w: 8, h: 12, r: [[2, 0, 4, 1, "w"], [1, 1, 6, 3, "w"], [2, 4, 4, 1, "w"], [3, 5, 2, 1, "w"], [2, 6, 4, 1, "w"], [3, 7, 2, 2, "w"],
    [2, 9, 4, 1, "w"], [1, 10, 6, 1, "w"], [0, 11, 8, 1, "w"],
    [5, 1, 2, 3, "s"], [4, 7, 1, 2, "s"], [5, 9, 1, 1, "s"], [5, 10, 2, 1, "s"], [5, 11, 3, 1, "s"], [2, 1, 1, 1, "h"]],
    p: { w: "#e0a860", s: "#a8703a", h: "#fbe3b4" } },
  det: { w: 12, h: 18, r: [[3, 0, 6, 2, "k"], [1, 2, 10, 1, "k"], [3, 1, 6, 1, "y"], [3, 3, 6, 3, "w"], [4, 6, 4, 1, "w"], [5, 7, 2, 1, "w"],
    [3, 8, 6, 1, "c"], [4, 9, 4, 3, "c"], [3, 12, 6, 1, "c"], [2, 13, 8, 2, "c"], [1, 15, 10, 1, "c"], [0, 16, 12, 1, "c"],
    [7, 3, 2, 3, "s"], [7, 9, 1, 3, "C"], [7, 12, 2, 1, "C"], [7, 13, 3, 2, "C"], [8, 15, 3, 1, "C"], [9, 16, 3, 1, "C"], [4, 3, 1, 1, "h"]],
    p: { k: "#4a2c1c", y: "#f2c14e", w: "#e0a860", s: "#a8703a", h: "#fbe3b4", c: "#3b5fb0", C: "#24407e" } },
  // A face-down evidence card on a pile, coloured like the evidence back (cards.css).
  card: { w: 10, h: 14, r: [[0, 0, 10, 14, "e"], [1, 1, 8, 12, "c"], [2, 2, 1, 1, "g"], [5, 2, 1, 1, "g"], [3, 4, 1, 1, "g"], [6, 4, 1, 1, "g"],
    [2, 6, 1, 1, "g"], [5, 6, 1, 1, "g"], [3, 8, 1, 1, "g"], [6, 8, 1, 1, "g"], [2, 10, 1, 1, "g"], [5, 10, 1, 1, "g"], [7, 2, 1, 1, "g"],
    [7, 6, 1, 1, "g"], [7, 10, 1, 1, "g"], [4, 11, 1, 1, "g"]], p: { e: "#d9a441", c: "#6e4a2c", g: "#5c3d23" } },
  // An empty pile: the dashed outline where a card would lie.
  slot: { w: 10, h: 14, r: [[0, 0, 2, 1, "e"], [4, 0, 2, 1, "e"], [8, 0, 2, 1, "e"], [0, 13, 2, 1, "e"], [4, 13, 2, 1, "e"], [8, 13, 2, 1, "e"],
    [0, 3, 1, 2, "e"], [0, 7, 1, 2, "e"], [0, 11, 1, 1, "e"], [9, 3, 1, 2, "e"], [9, 7, 1, 2, "e"], [9, 11, 1, 1, "e"]],
    p: { e: "#f0e2c4" }, bare: true },
  turn: { w: 7, h: 4, r: [[0, 0, 7, 1, "k"], [1, 1, 5, 1, "k"], [2, 2, 3, 1, "k"], [3, 3, 1, 1, "k"], [1, 0, 2, 1, "h"]], p: { k: "#f2c14e", h: "#ffe9a8" } },
  down: { w: 7, h: 4, r: [[0, 0, 7, 1, "k"], [1, 1, 5, 1, "k"], [2, 2, 3, 1, "k"], [3, 3, 1, 1, "k"], [1, 0, 2, 1, "h"]], p: { k: "#ff6f9a", h: "#ffc2d2" } },
  more: { w: 7, h: 4, r: [[0, 0, 7, 1, "k"], [1, 1, 5, 1, "k"], [2, 2, 3, 1, "k"], [3, 3, 1, 1, "k"]], p: { k: "#f2c14e" } },
  left: { w: 8, h: 7, r: [[3, 0, 1, 1, "w"], [2, 1, 2, 1, "w"], [1, 2, 7, 1, "w"], [0, 3, 8, 1, "w"], [1, 4, 7, 1, "w"], [2, 5, 2, 1, "w"], [3, 6, 1, 1, "w"]],
    p: { w: "#fff3dc" } },
  skip: { w: 11, h: 9, r: [[0, 0, 1, 9, "w"], [1, 1, 1, 7, "w"], [2, 2, 1, 5, "w"], [3, 3, 1, 3, "w"], [4, 4, 1, 1, "w"],
    [6, 0, 1, 9, "w"], [7, 1, 1, 7, "w"], [8, 2, 1, 5, "w"], [9, 3, 1, 3, "w"], [10, 4, 1, 1, "w"]], p: { w: "#f4e9d0" } },
  // AUTO (auto.js): one triangle over three dots, so it is never taken for the skip's two triangles. Lit, the
  // button turns gold and the mark goes dark on it with no outline, which would run the three dots into a bar.
  auto: { w: 10, h: 12, r: AUTO_MARK, p: { w: "#f4e9d0" } },
  autoOn: { w: 10, h: 12, r: AUTO_MARK, p: { w: "#2a1520" }, bare: true },
  right: { w: 8, h: 7, r: [[4, 0, 1, 1, "w"], [4, 1, 2, 1, "w"], [0, 2, 7, 1, "w"], [0, 3, 8, 1, "w"], [0, 4, 7, 1, "w"], [4, 5, 2, 1, "w"], [4, 6, 1, 1, "w"]],
    p: { w: "#f2c14e" } },
  // A speech bubble's tail: open at the top so it joins the bubble frame above it.
  tail: { w: 6, h: 6, r: [[0, 0, 6, 2, "p"], [0, 2, 4, 1, "p"], [0, 3, 3, 1, "p"], [0, 4, 2, 1, "p"], [0, 5, 1, 1, "p"], [4, 1, 2, 1, "s"], [3, 2, 1, 1, "s"]],
    p: { p: "#f4ead6", s: "#d6c4a2" }, open: true, ol: "#3b2128" },
  // Entry kinds without art of their own: a room's door, a written record, an unnamed item.
  door: { w: 10, h: 14, r: [[0, 0, 10, 14, "f"], [1, 1, 8, 13, "d"], [2, 2, 6, 5, "p"], [2, 8, 6, 5, "p"], [6, 7, 1, 1, "k"], [2, 2, 6, 1, "h"]],
    p: { f: "#5d3a1e", d: "#9a6b45", p: "#b8865a", k: "#f2c14e", h: "#d2a477" } },
  quote: { w: 12, h: 14, r: [[0, 0, 12, 14, "p"], [0, 0, 12, 1, "h"], [2, 3, 8, 1, "l"], [2, 6, 8, 1, "l"], [2, 9, 5, 1, "l"], [8, 10, 3, 3, "r"], [9, 11, 1, 1, "R"]],
    p: { p: "#f4ead6", h: "#fffaf0", l: "#8e6f68", r: "#b8364a", R: "#dc6075" } },
  // A question (ask.js): a question mark, and the tick that takes its place once the question is asked.
  ask: { w: 7, h: 9, r: [[1, 0, 5, 1, "q"], [0, 1, 2, 1, "q"], [5, 1, 2, 2, "q"], [4, 3, 2, 1, "q"], [3, 4, 2, 2, "q"], [3, 7, 2, 2, "q"]],
    p: { q: "#8fd3ff" } },
  asked: { w: 9, h: 6, r: [[7, 0, 2, 1, "t"], [6, 1, 2, 1, "t"], [5, 2, 2, 1, "t"], [0, 3, 2, 1, "t"], [4, 3, 2, 1, "t"], [1, 4, 4, 1, "t"],
    [2, 5, 2, 1, "t"]], p: { t: "#9fc6da" } },
  // Agreeing with a hypothesis (chain.js): the tick, bold, in the agree colour (style.css --agree).
  agree: { w: 11, h: 7, r: [[8, 0, 3, 1, "t"], [7, 1, 3, 1, "t"], [6, 2, 3, 1, "t"], [0, 3, 3, 1, "t"], [5, 3, 3, 1, "t"], [1, 4, 6, 1, "t"],
    [2, 5, 4, 1, "t"], [3, 6, 2, 1, "t"], [8, 0, 3, 1, "h"], [0, 3, 2, 1, "h"]], p: { t: "#6fe3c1", h: "#c4fff0" } },
  box: { w: 12, h: 11, r: [[1, 3, 10, 8, "b"], [0, 1, 12, 3, "t"], [5, 1, 2, 10, "s"], [0, 1, 12, 1, "h"]],
    p: { b: "#a8703a", t: "#c98a3c", s: "#f2c14e", h: "#eab866" } },
  stairs: { w: 8, h: 8, r: [[0, 6, 8, 2, "s"], [2, 4, 6, 2, "s"], [4, 2, 4, 2, "s"], [6, 0, 2, 2, "s"], [0, 6, 8, 1, "h"], [2, 4, 6, 1, "h"], [4, 2, 4, 1, "h"], [6, 0, 2, 1, "h"]],
    p: { s: "#8d7652", h: "#cdb78e" } },
};

// A drawing on a dot grid, for pictures easier to describe as shapes than as rect lists (the card
// art in cardart.js). Shapes fill every dot whose centre they cover; a null colour clears dots.
class Dots {
  constructor(w, h) {
    this.w = w;
    this.h = h;
    this.g = Array.from({ length: h }, () => Array(w).fill(null));
  }

  // Rows of palette keys, "." for clear.
  static rows(rows, pal) {
    const s = new Dots(rows[0].length, rows.length);
    rows.forEach((row, y) => [...row].forEach((k, x) => { if (k !== ".") s.g[y][x] = pal[k]; }));
    return s;
  }

  px(x, y, c) { if (x >= 0 && x < this.w && y >= 0 && y < this.h) this.g[y][x] = c; return this; }

  rect(x, y, w, h, c) {
    for (let j = y; j < y + h; j++) for (let i = x; i < x + w; i++) this.px(i, j, c);
    return this;
  }

  where(test, c) {
    for (let y = 0; y < this.h; y++) for (let x = 0; x < this.w; x++) if (test(x + 0.5, y + 0.5)) this.px(x, y, c);
    return this;
  }

  // Recolours only dots already drawn (shading inside a shape).
  paint(test, c) { return this.where((x, y) => test(x, y) && this.g[Math.floor(y)][Math.floor(x)] !== null, c); }

  disc(cx, cy, r, c) { return this.where((x, y) => (x - cx) ** 2 + (y - cy) ** 2 <= r * r, c); }

  ring(cx, cy, r0, r1, c) {
    return this.where((x, y) => { const d = (x - cx) ** 2 + (y - cy) ** 2; return d > r0 * r0 && d <= r1 * r1; }, c);
  }

  poly(pts, c) {
    return this.where((x, y) => {
      let hit = false;
      pts.forEach(([x1, y1], i) => {
        const [x2, y2] = pts[(i + 1) % pts.length];
        if ((y1 > y) !== (y2 > y) && x < ((x2 - x1) * (y - y1)) / (y2 - y1) + x1) hit = !hit;
      });
      return hit;
    }, c);
  }

  // A thick line: every dot within r of the segment.
  seg(x0, y0, x1, y1, r, c) {
    const dx = x1 - x0, dy = y1 - y0;
    return this.where((x, y) => {
      const t = Math.max(0, Math.min(1, ((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy)));
      return (x - x0 - t * dx) ** 2 + (y - y0 - t * dy) ** 2 <= r * r;
    }, c);
  }

  blit(other, ox, oy) {
    other.g.forEach((row, y) => row.forEach((c, x) => { if (c) this.px(ox + x, oy + y, c); }));
    return this;
  }

  // The drawing with a one-dot outline grown around it, one dot larger on every side. An open top
  // leaves the outline off the top row and the row beside it (the bubble tail joins a frame there).
  outlined(ol = "#140a10", openTop = false) {
    const o = new Dots(this.w + 2, this.h + 2).blit(this, 1, 1);
    const near = (x, y) => [[1, 0], [-1, 0], [0, 1], [0, -1]].some(([dx, dy]) => o.g[y + dy]?.[x + dx]);
    const edge = [];
    for (let y = openTop ? 2 : 0; y < o.h; y++) for (let x = 0; x < o.w; x++) if (!o.g[y][x] && near(x, y)) edge.push([x, y]);
    for (const [x, y] of edge) o.g[y][x] = ol;
    return o;
  }
}

// A rect-list sprite as a drawing.
function spriteDots(d) {
  if (d.dots) return d.dots;
  const s = new Dots(d.w, d.h);
  for (const [x, y, w, h, k] of d.r) s.rect(x, y, w, h, d.p[k]);
  return s;
}

// A drawing as SVG paths, one per colour, each row run a one-dot-high rectangle.
function dotPaths(s) {
  const runs = new Map();
  s.g.forEach((row, y) => {
    for (let x = 0; x < s.w;) {
      const c = row[x];
      let e = x + 1;
      while (e < s.w && row[e] === c) e++;
      if (c) runs.set(c, (runs.get(c) || "") + `M${x} ${y}h${e - x}v1h-${e - x}z`);
      x = e;
    }
  });
  return [...runs].map(([c, d]) => `<path fill="${c}" d="${d}"/>`).join("");
}

// A sprite outlined as SPR describes it, as SVG paths; worked out once per sprite.
const spriteCache = new Map();

function spriteRects(name) {
  if (!spriteCache.has(name)) {
    const d = SPR[name];
    const dots = spriteDots(d);
    const s = d.bare ? new Dots(dots.w + 2, dots.h + 2).blit(dots, 1, 1) : dots.outlined(d.ol, d.open);
    spriteCache.set(name, { W: s.w, H: s.h, rects: dotPaths(s) });
  }
  return spriteCache.get(name);
}

function svgSprite({ W, H, rects }, cls) {
  return `<svg class="spr ${cls}" style="--w:${W};--h:${H}" viewBox="0 0 ${W} ${H}" shape-rendering="crispEdges" aria-hidden="true">${rects}</svg>`;
}

// Inline sprite; its CSS size is its dot count times var(--dot) (style.css .spr).
function sprite(name, cls = "") {
  return svgSprite(spriteRects(name), cls);
}

// A drawing made on the spot (a slice of the board, a pip) as an inline sprite, drawn as it is.
function dotSprite(s, cls = "") {
  return svgSprite({ W: s.w, H: s.h, rects: dotPaths(s) }, cls);
}

// The same sprite as a CSS image, for pseudo-elements (the bubble tail, the keyword marker).
function spriteUrl(name) {
  const { W, H, rects } = spriteRects(name);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" shape-rendering="crispEdges">${rects}</svg>`;
  return `url("data:image/svg+xml,${encodeURIComponent(svg)}")`;
}

function fillSprites(root) {
  root.querySelectorAll("[data-spr]").forEach((n) => { n.innerHTML = sprite(n.dataset.spr); });
}

for (const name of ["tail", "down", "more"]) document.documentElement.style.setProperty(`--spr-${name}`, spriteUrl(name));

// ---- item pictures redrawn in dots -----------------------------------------------

// An item picture becomes an icon n dots square. Scaling it down smoothly would blur it, so it is
// redrawn on the icon's grid instead: each cell gets one palette colour and is either solid or clear.
//   grid       the picture cut into n x n cells on whole source pixels
//   palette    5-bit colour bins of the opaque pixels, a greedy farthest-colour start, then k-means,
//              so a small but distinct colour (a red tag, a gold key) keeps its own entry
//   colour     the cell's most frequent palette entry, or a clearly darker one that covers 30% of
//              it, which keeps the thin outlines a plain majority would drop
//   alpha      solid when half the cell is; one pass drops lone dots and 1-cell spurs and fills
//              1-cell notches, then detached bits under 1/1000 of the grid go
//   specks     a colour no neighbour shares, in a field of one similar colour, takes that colour
// Ties always go to the lowest index, so the same picture always gives the same dots.

const PIX_ALPHA_CUT = 128;
const PIX_COLORS = 28;
const PIX_SEED_FLOOR = 0.0002; // bins with less than this share of the opaque pixels never seed an entry
const PIX_KMEANS_STEPS = 10;
const PIX_DARK_SHARE = 0.3; // a darker entry needs this share of the cell's opaque pixels to win it
const PIX_DARK_STEP = 64; // ... and must be at least this much darker (luma, 0-255) than the majority
const PIX_PART_SHARE = 0.001; // detached bits smaller than this share of the grid (at least 3 cells) go
const PIX_SPECK_VOTES = 4; // a speck takes the colour held by at least this many of its 8 neighbours
const PIX_SPECK_DIST = 40; // ... when that colour is this close (in pixYcc space)
const PIX_SIDES = [[-1, 0], [0, -1], [0, 1], [1, 0]];
const PIX_AROUND = [[-1, -1], [-1, 0], [-1, 1], [0, -1], [0, 1], [1, -1], [1, 0], [1, 1]];

// Cell edges along one side of the picture, on whole pixels.
function pixBounds(size, n) {
  return Array.from({ length: n + 1 }, (_, i) => Math.floor(size * i / n + 0.5));
}

// Luma and scaled colour differences; squared distance here stands in for perceived difference.
function pixYcc(r, g, b) {
  const y = 0.299 * r + 0.587 * g + 0.114 * b;
  return [y, 0.564 * (b - y), 0.713 * (r - y)];
}

function pixD2(a, b) {
  const d0 = a[0] - b[0], d1 = a[1] - b[1], d2 = a[2] - b[2];
  return d0 * d0 + d1 * d1 + d2 * d2;
}

function pixNearest(p, centers) {
  let best = Infinity, idx = 0;
  for (let k = 0; k < centers.length; k++) {
    const d = pixD2(p, centers[k]);
    if (d < best) { best = d; idx = k; }
  }
  return idx;
}

const pixBin = (data, i) => ((data[i] >> 3) << 10) | ((data[i + 1] >> 3) << 5) | (data[i + 2] >> 3);

// The palette (int RGB triples) for the opaque pixels; empty when there are none.
function pixPalette(data) {
  const cnt = new Float64Array(32768), sr = new Float64Array(32768), sg = new Float64Array(32768), sb = new Float64Array(32768);
  let n = 0;
  for (let i = 0; i < data.length; i += 4) {
    if (data[i + 3] < PIX_ALPHA_CUT) continue;
    const key = pixBin(data, i);
    cnt[key]++; sr[key] += data[i]; sg[key] += data[i + 1]; sb[key] += data[i + 2];
    n++;
  }
  if (!n) return [];
  const keys = [];
  for (let k = 0; k < 32768; k++) if (cnt[k]) keys.push(k);
  const pts = keys.map((k) => pixYcc(sr[k] / cnt[k], sg[k] / cnt[k], sb[k] / cnt[k]));

  // Greedy start: the most common bin, then again and again the bin farthest from every pick,
  // weighted by sqrt(count) so both a large gradient and a small distinct patch get a say.
  const seedable = keys.map((k) => cnt[k] >= PIX_SEED_FLOOR * n);
  const nSeedable = seedable.filter(Boolean).length;
  let first = 0;
  for (let j = 1; j < keys.length; j++) if (cnt[keys[j]] > cnt[keys[first]]) first = j;
  const picks = [first];
  const best = pts.map((p) => pixD2(p, pts[first]));
  while (picks.length < Math.min(PIX_COLORS, nSeedable)) {
    let k = 0, top = -Infinity;
    for (let j = 0; j < keys.length; j++) {
      const s = seedable[j] ? best[j] * Math.sqrt(cnt[keys[j]]) : -1;
      if (s > top) { top = s; k = j; }
    }
    if (top <= 0) break;
    picks.push(k);
    for (let j = 0; j < keys.length; j++) best[j] = Math.min(best[j], pixD2(pts[j], pts[k]));
  }
  let center = picks.map((j) => { const k = keys[j]; return [sr[k] / cnt[k], sg[k] / cnt[k], sb[k] / cnt[k]]; });

  for (let step = 0; step < PIX_KMEANS_STEPS; step++) {
    const cy = center.map((c) => pixYcc(c[0], c[1], c[2]));
    const acc = center.map(() => [0, 0, 0, 0]);
    for (let j = 0; j < keys.length; j++) {
      const a = acc[pixNearest(pts[j], cy)], k = keys[j];
      a[0] += sr[k]; a[1] += sg[k]; a[2] += sb[k]; a[3] += cnt[k];
    }
    // An emptied entry keeps its colour.
    const next = center.map((c, k) => (acc[k][3] ? [acc[k][0] / acc[k][3], acc[k][1] / acc[k][3], acc[k][2] / acc[k][3]] : c));
    const same = next.every((c, k) => c[0] === center[k][0] && c[1] === center[k][1] && c[2] === center[k][2]);
    center = next;
    if (same) break;
  }

  return center.map((c) => c.map((v) => Math.floor(v + 0.5)));
}

// The colour most common among the opaque cells listed, the first one met on ties.
function pixVote(cells, on, pick) {
  const votes = new Map();
  for (const c of cells) if (on[c]) votes.set(pick[c], (votes.get(pick[c]) || 0) + 1);
  let field = -1, most = 0;
  for (const c of cells) if (on[c] && votes.get(pick[c]) > most) { most = votes.get(pick[c]); field = pick[c]; }
  return [field, most];
}

// Size of the 8-connected part each opaque cell belongs to.
function pixParts(on, w, h) {
  const size = new Int32Array(w * h), seen = new Uint8Array(w * h);
  for (let start = 0; start < w * h; start++) {
    if (!on[start] || seen[start]) continue;
    seen[start] = 1;
    const members = [start];
    for (let q = 0; q < members.length; q++) {
      const i = Math.floor(members[q] / w), j = members[q] % w;
      for (const [di, dj] of PIX_AROUND) {
        const y = i + di, x = j + dj, c = y * w + x;
        if (y >= 0 && y < h && x >= 0 && x < w && on[c] && !seen[c]) { seen[c] = 1; members.push(c); }
      }
    }
    for (const c of members) size[c] = members.length;
  }
  return size;
}

// image: { data, width, height } with RGBA bytes. Returns the w x h dots as RGBA bytes.
function pixelize({ data, width: W, height: H }, w, h) {
  const xb = pixBounds(W, w), yb = pixBounds(H, h);
  const pal = pixPalette(data);
  const K = pal.length, N = w * h;
  const palYcc = pal.map(([r, g, b]) => pixYcc(r, g, b));
  // Palette index per colour bin, judged by the bin's centre and filled in as bins turn up.
  const lut = new Int16Array(32768).fill(-1);
  const entry = (key) => {
    if (lut[key] < 0) lut[key] = pixNearest(pixYcc(((key >> 10) & 31) * 8 + 4, ((key >> 5) & 31) * 8 + 4, (key & 31) * 8 + 4), palYcc);
    return lut[key];
  };

  const total = new Int32Array(N), solid = new Int32Array(N), hist = new Int32Array(N * K);
  for (let ci = 0; ci < h; ci++) {
    for (let y = yb[ci]; y < yb[ci + 1]; y++) {
      for (let cj = 0; cj < w; cj++) {
        const c = ci * w + cj;
        for (let x = xb[cj]; x < xb[cj + 1]; x++) {
          const i = (y * W + x) * 4;
          total[c]++;
          if (data[i + 3] < PIX_ALPHA_CUT) continue;
          solid[c]++;
          hist[c * K + entry(pixBin(data, i))]++;
        }
      }
    }
  }

  const luma = pal.map(([r, g, b]) => 0.299 * r + 0.587 * g + 0.114 * b);
  let pick = new Int32Array(N), on = new Uint8Array(N);
  for (let c = 0; c < N; c++) {
    const row = hist.subarray(c * K, c * K + K);
    let major = 0;
    for (let p = 1; p < K; p++) if (row[p] > row[major]) major = p;
    let dark = -1, top = -1;
    for (let p = 0; p < K; p++) {
      if (row[p] > 0 && row[p] >= PIX_DARK_SHARE * solid[c] && luma[p] <= luma[major] - PIX_DARK_STEP && row[p] > top) { top = row[p]; dark = p; }
    }
    pick[c] = dark >= 0 ? dark : major;
    on[c] = total[c] > 0 && solid[c] * 2 >= total[c] ? 1 : 0;
  }

  // Lone dots, 1-cell spurs and 1-cell notches, all decided on the grid as it was before the pass.
  // Off-grid neighbours copy the edge cell, so a picture cut by its edge keeps that edge.
  const clamp = (v, n) => Math.min(Math.max(v, 0), n - 1);
  const on2 = new Uint8Array(N), pick2 = pick.slice();
  for (let i = 0; i < h; i++) {
    for (let j = 0; j < w; j++) {
      const c = i * w + j;
      const sides = PIX_SIDES.map(([di, dj]) => clamp(i + di, h) * w + clamp(j + dj, w));
      const nOn = sides.reduce((s, n) => s + on[n], 0);
      if (on[c]) on2[c] = nOn >= 2 ? 1 : 0;
      else if (nOn >= 3) { on2[c] = 1; pick2[c] = pixVote(sides, on, pick)[0]; }
    }
  }
  on = on2; pick = pick2;

  const size = pixParts(on, w, h), minPart = Math.max(3, Math.ceil(PIX_PART_SHARE * w * h));
  for (let c = 0; c < N; c++) if (on[c] && size[c] < minPart) on[c] = 0;

  // Specks: decided on the grid as it was before the pass; off-grid neighbours do not count.
  const pick3 = pick.slice();
  for (let i = 0; i < h; i++) {
    for (let j = 0; j < w; j++) {
      const c = i * w + j;
      if (!on[c]) continue;
      const near = [];
      for (const [di, dj] of PIX_AROUND) {
        const y = i + di, x = j + dj;
        if (y >= 0 && y < h && x >= 0 && x < w) near.push(y * w + x);
      }
      if (near.some((n) => on[n] && pick[n] === pick[c])) continue;
      const [field, votes] = pixVote(near, on, pick);
      if (votes >= PIX_SPECK_VOTES && pixD2(palYcc[pick[c]], palYcc[field]) <= PIX_SPECK_DIST * PIX_SPECK_DIST) pick3[c] = field;
    }
  }
  pick = pick3;

  const out = new Uint8ClampedArray(N * 4);
  for (let c = 0; c < N; c++) if (on[c]) out.set([...pal[pick[c]], 255], c * 4);
  return out;
}

// The picture's own RGBA bytes. A 2D canvas would hand them back through premultiplied alpha, which
// moves semi-transparent pixels by +-1, and the palette step is sensitive enough to that to change a
// good share of the dots of a picture with soft edges. A WebGL texture uploaded without
// premultiplication or colour conversion reads back exactly what the file holds.
let pixGl = null;

function pixRead(img) {
  if (!pixGl || pixGl.isContextLost()) pixGl = document.createElement("canvas").getContext("webgl");
  const gl = pixGl;
  if (!gl) throw new Error("WebGL is not available, so picture pixels cannot be read exactly");
  const W = img.naturalWidth, H = img.naturalHeight, tex = gl.createTexture(), fb = gl.createFramebuffer();
  try {
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
    gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) throw new Error(`cannot read a ${W}x${H} picture back from WebGL`);
    const data = new Uint8Array(W * H * 4);
    gl.readPixels(0, 0, W, H, gl.RGBA, gl.UNSIGNED_BYTE, data);
    const err = gl.getError();
    if (err !== gl.NO_ERROR || gl.isContextLost()) throw new Error(`WebGL read failed (error ${err})`);
    return { data, width: W, height: H };
  } finally {
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.deleteFramebuffer(fb);
    gl.deleteTexture(tex);
  }
}

// An item icon n dots square as a PNG data URL.
function itemDots(img, n) {
  const canvas = document.createElement("canvas");
  canvas.width = n;
  canvas.height = n;
  canvas.getContext("2d").putImageData(new ImageData(pixelize(pixRead(img), n, n), n, n), 0, 0);
  return canvas.toDataURL();
}

// Portraits and pixel-art sources share one image per URL.
const sourceImages = new Map();

function sourceImage(src) {
  if (!sourceImages.has(src)) {
    const img = new Image();
    img.src = src;
    sourceImages.set(src, img);
  }
  return sourceImages.get(src);
}

// Worked out once per picture and size.
const pixCache = new Map();

function pixelArt(src, n) {
  const key = `${n}/${src}`;
  if (!pixCache.has(key)) {
    const img = sourceImage(src);
    pixCache.set(key, img.decode().then(
      () => itemDots(img, n),
      () => { throw new Error(`image did not load: ${src}`); },
    ));
  }
  return pixCache.get(key);
}

// A placeholder <img> that gets its dots once the picture is redrawn (see the observer below).
function pixImg(src, n) {
  return `<img class="pix" data-src="${src}" style="--n:${n}" data-n="${n}" alt="">`;
}

function hydratePix(img) {
  pixelArt(img.dataset.src, Number(img.dataset.n)).then(
    (url) => { img.src = url; },
    (e) => console.warn(e.message));
}

new MutationObserver((records) => {
  for (const r of records) for (const node of r.addedNodes) {
    if (node.nodeType !== 1) continue;
    if (node.matches("img.pix:not([src])")) hydratePix(node);
    node.querySelectorAll("img.pix:not([src])").forEach(hydratePix);
  }
}).observe(document.body, { childList: true, subtree: true });

fillSprites(document);
