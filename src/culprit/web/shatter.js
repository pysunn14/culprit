// The break: the last pick of a debate's chain is right (app.js submit, "done"), and the statement it broke
// shatters before the talk after the answer. The statement stands on a band across the dimmed screen,
// leaning like the cut-in lines, and holds still a moment; then the challenged word is struck (a white burst
// on it, cracks running out from it, the band jolting), the band flies apart in shards under a white flash,
// and the player's cut-in comes in from the side with "논파!" stamped on it. About a second and a half.
//
// The band is drawn in dots on canvases, a canvas pixel to a font dot, at the cut-in lines' dot size
// (hud.css #statement), so it breaks along dot edges: every dot of the band goes to one shard, the one whose
// seed is nearest (seeds lie close together round the word and ever farther apart along the band, so the
// shards are small by the word and large far off), and the dots where two shards meet are the cracks. The
// script lays the pieces; when each moves is in shatter.css, and the script only waits for the whole to end,
// so slowing the page's animations (a headless check) slows the break with them.
//
// A debate solved by agreeing with a hypothesis (찬동, chain.js agreeing) bears its word out instead: the band
// holds whole, the word is struck and the band rings in the agree colour, and the cut-in stamps "찬동!" in it.
//
// Kept still (hud.js reducedMotion) it is a single cut held for a moment: the band in shards a dot or two
// apart (whole when agreeing), the burst on the word, the cut-in and the word. Either way it is part of the
// story the skip passes over (skip.js). It says nothing, so the talk log (log.js) never hears of it.
const SHATTER_WORD = "논파!";
const AGREE_WORD = "찬동!";
const SHATTER_STILL_MS = 1300;
const SHATTER_FONT = '15px "Galmuri14"'; // the dot font at one canvas pixel to its dot (style.css)
const BAND_MAX_LINES = 3; // a longer statement is set in smaller dots, a device pixel at a time
const BAND_LINE = 20; // dots per line of text, as the cut-in lines (hud.css #statement)
const BAND_PAD = 6; // dots of fill above and below the text
const BAND_MARGIN = 24; // CSS pixels kept clear of the screen's sides by the longest line
const BAND_REACH = 1.16; // the band's length over the screen's width, so its ends stay off the screen when leaning
// The band's rows, from its top edge down and from its bottom edge up: a dark outline, a gold rim lit from
// above, a dark line, and between them a wine fill with a lit first row and a shaded last one, crossed by
// faint streaks of sheen so the shards read as glass when they turn.
const BAND_TOP = ["--ol", "#ffe28a", "--gold", "--ol"];
const BAND_BOTTOM = ["--ol", "#b07f22", "--gold", "--ol"];
const BAND_FILL = ["#6b1a28", "#4a101a", "#33091a"];
const BAND_SHEEN = "#5e1a2a";
const CRACK_REACH = 18; // dots from the word that the first cracks run (the rest come a beat later)
const STAR_REACH = 23; // dots from the burst's middle to the tips of its long rays

function rgbOf(color) {
  const hex = color.startsWith("--") ? getComputedStyle(document.documentElement).getPropertyValue(color).trim() : color;
  if (!/^#[0-9a-f]{6}$/i.test(hex)) throw new Error(`the break is drawn in six-digit colours, not ${color} (${hex})`);
  const n = parseInt(hex.slice(1), 16);
  return [n >> 16, (n >> 8) & 255, n & 255];
}

// The same statement breaks the same way every time.
function seededRandom(text) {
  let h = 2166136261;
  for (const ch of text) h = Math.imul(h ^ ch.codePointAt(0), 16777619);
  return () => {
    h = (h + 0x6d2b79f5) | 0;
    let t = Math.imul(h ^ (h >>> 15), 1 | h);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ---- the statement on the band ---------------------------------------------------------

// The statement letter by letter: the broken word's letters marked, bold ones (talk.js BOLD) marked bold.
function bandLetters(statement, fact) {
  const letters = [];
  for (const seg of statement.segments) {
    const add = (text, bold) => {
      for (const ch of text) letters.push({ ch: /\s/.test(ch) ? " " : ch, bold, kw: seg.fact === fact });
    };
    let at = 0;
    for (const m of seg.text.matchAll(BOLD)) {
      add(seg.text.slice(at, m.index), false);
      add(m[1], true);
      at = m.index + m[0].length;
    }
    add(seg.text.slice(at), false);
  }
  return letters;
}

// The letters in lines no wider than `room` dots, broken between words as the cut-in lines are (keep-all),
// a word longer than a line broken anywhere. Each letter takes its advance in whole dots, `w`.
function bandLines(letters, room, advance) {
  const words = [];
  for (const letter of letters) {
    const last = words[words.length - 1];
    const space = letter.ch === " ";
    if (last && last.space === space) last.letters.push(letter);
    else words.push({ space, letters: [letter] });
  }
  const lines = [[]];
  let width = 0;
  const put = (letter) => {
    const w = advance(letter.ch);
    if (width + w > room && lines[lines.length - 1].length) {
      lines.push([]);
      width = 0;
    }
    lines[lines.length - 1].push({ ...letter, w });
    width += w;
  };
  for (const word of words) {
    const w = word.letters.reduce((sum, l) => sum + advance(l.ch), 0);
    if (word.space) {
      if (width && width + w <= room) word.letters.forEach(put);
      else if (width) { lines.push([]); width = 0; }
      continue;
    }
    if (width && width + w > room) { lines.push([]); width = 0; }
    word.letters.forEach(put);
  }
  return lines.map((line) => {
    while (line.length && line[line.length - 1].ch === " ") line.pop();
    return { letters: line, width: line.reduce((sum, l) => sum + l.w, 0) };
  }).filter((line) => line.letters.length);
}

// The band in dots, W by H, and the statement over it as the cut-in lines are drawn: white dot text with the
// broken word pink and underlined, a dark one-dot outline, a soft shadow two dots down. Returns the pixels
// and where the word is struck: the middle of its first line.
function drawBand(W, H, lines) {
  const pixels = new Uint8ClampedArray(W * H * 4);
  const top = BAND_TOP.map(rgbOf), bottom = BAND_BOTTOM.map(rgbOf), fill = BAND_FILL.map(rgbOf), sheen = rgbOf(BAND_SHEEN);
  const edge = top.length;
  for (let y = 0; y < H; y++) {
    const inFill = y >= edge && y < H - edge;
    const row = y < edge ? top[y] : y >= H - edge ? bottom[H - 1 - y] : y === edge ? fill[0] : y === H - edge - 1 ? fill[2] : fill[1];
    for (let x = 0; x < W; x++) {
      const streak = (x + y) % 96;
      pixels.set(inFill && (streak < 3 || streak === 6) ? sheen : row, (y * W + x) * 4);
      pixels[(y * W + x) * 4 + 3] = 255;
    }
  }

  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const g = canvas.getContext("2d", { willReadFrequently: true });
  g.font = SHATTER_FONT;
  g.textBaseline = "alphabetic";
  const m = g.measureText("가");
  const rise = Math.round((BAND_LINE - m.fontBoundingBoxAscent - m.fontBoundingBoxDescent) / 2 + m.fontBoundingBoxAscent);
  const kw = getComputedStyle(document.documentElement).getPropertyValue("--kw").trim();
  const first = edge + BAND_PAD;
  let struck = null;
  lines.forEach((line, i) => {
    const base = first + i * BAND_LINE + rise;
    let x = Math.round((W - line.width) / 2);
    let from = null;
    for (const l of line.letters) {
      g.fillStyle = l.kw ? kw : "#fff";
      g.fillText(l.ch, x, base);
      if (l.bold) g.fillText(l.ch, x + 1, base);
      if (l.kw) {
        g.fillRect(x, base + 2, l.w, 1);
        if (from === null) from = x;
        if (!struck) struck = { line: i, from };
        if (struck.line === i) struck.to = x + l.w;
      }
      x += l.w;
    }
  });
  if (!struck) throw new Error("the broken word is not on the band");

  // Dot text drawn at its own size covers whole pixels; the threshold keeps it so if a glyph edge is not.
  const text = g.getImageData(0, 0, W, H).data;
  const ink = new Uint8Array(W * H); // 1: a letter's dot, 2: its outline
  for (let i = 0; i < W * H; i++) if (text[i * 4 + 3] >= 128) ink[i] = 1;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = y * W + x;
      if (ink[i]) continue;
      if ((x > 0 && ink[i - 1] === 1) || (x < W - 1 && ink[i + 1] === 1) || (y > 0 && ink[i - W] === 1) || (y < H - 1 && ink[i + W] === 1)) ink[i] = 2;
    }
  }
  const ol = rgbOf("--ol");
  for (let i = W * H - 1; i >= 0; i--) {
    const p = i * 4;
    if (ink[i] === 1) pixels.set([text[p], text[p + 1], text[p + 2]], p);
    else if (ink[i] === 2) pixels.set(ol, p);
    else if (i >= 2 * W && ink[i - 2 * W]) for (let k = 0; k < 3; k++) pixels[p + k] *= .55;
  }
  return { pixels, struck: [Math.round((struck.from + struck.to) / 2), first + struck.line * BAND_LINE + BAND_LINE / 2] };
}

// ---- the shards ------------------------------------------------------------------------------

// Where the band breaks round: the struck point, rings of seeds close about it (wider than high, as the band
// is), and seeds ever farther apart along the band each way, a second one in the nearer pieces.
function shardSeeds(W, H, [sx, sy], random) {
  const seeds = [[sx, sy]];
  for (const [n, r] of [[6, 5], [8, 12], [9, 22]]) {
    const turn = random() * Math.PI * 2;
    for (let k = 0; k < n; k++) {
      const a = turn + (k + random() * .5) * 2 * Math.PI / n;
      const reach = r * (.8 + random() * .4);
      seeds.push([sx + Math.cos(a) * reach * 1.6, sy + Math.sin(a) * reach]);
    }
  }
  for (let d = 34; sx - d > -40 || sx + d < W + 40; d *= 1.32) {
    for (const side of [-1, 1]) {
      const x = sx + side * d * (.9 + random() * .2);
      seeds.push([x, H * (.2 + random() * .6)]);
      if (d < 140) seeds.push([x + side * d * .16, random() < .5 ? H * .05 : H * .95]);
    }
  }
  return seeds;
}

// Every dot of the band to its nearest seed. The cracks are the dots whose right or lower neighbour is in
// another shard.
function breakBand(W, H, seeds) {
  const owner = new Int32Array(W * H);
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      let best = 0, near = Infinity;
      for (let s = 0; s < seeds.length; s++) {
        const dx = x - seeds[s][0], dy = y - seeds[s][1];
        const d = dx * dx + dy * dy;
        if (d < near) { near = d; best = s; }
      }
      owner[y * W + x] = best;
    }
  }
  const crack = new Uint8Array(W * H);
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = y * W + x;
      crack[i] = (x < W - 1 && owner[i] !== owner[i + 1]) || (y < H - 1 && owner[i] !== owner[i + W]) ? 1 : 0;
    }
  }
  return { owner, crack };
}

// A canvas of dots `w` by `h`, shown `dot` CSS pixels to a dot at dot (x, y) of the band.
function dotCanvas(cls, w, h, pixels, dot, x = 0, y = 0) {
  const canvas = document.createElement("canvas");
  canvas.className = cls;
  canvas.width = w;
  canvas.height = h;
  canvas.getContext("2d").putImageData(new ImageData(pixels, w, h), 0, 0);
  Object.assign(canvas.style, { left: `${x * dot}px`, top: `${y * dot}px`, width: `${w * dot}px`, height: `${h * dot}px` });
  return canvas;
}

// Each shard on its own canvas, its cracked edge drawn white, with where it flies (shatter.css shard-fly):
// away from the struck point, the near ones faster, turning more and coming at the viewer, then falling.
// Kept still, a shard sits a dot or two out from where it broke (--gx, --gy).
function shardCanvases(W, H, band, { owner, crack }, struck, dot, random) {
  const shards = new Map();
  for (let i = 0; i < W * H; i++) {
    const x = i % W, y = (i - x) / W;
    let s = shards.get(owner[i]);
    if (!s) shards.set(owner[i], s = { x0: x, x1: x, y0: y, y1: y, sx: 0, sy: 0, n: 0 });
    s.x0 = Math.min(s.x0, x); s.x1 = Math.max(s.x1, x); s.y0 = Math.min(s.y0, y); s.y1 = Math.max(s.y1, y);
    s.sx += x; s.sy += y; s.n += 1;
  }
  const px = (dots) => `${(dots * dot).toFixed(2)}px`;
  return [...shards].map(([id, s]) => {
    const w = s.x1 - s.x0 + 1, h = s.y1 - s.y0 + 1;
    const pixels = new Uint8ClampedArray(w * h * 4);
    for (let y = s.y0; y <= s.y1; y++) {
      for (let x = s.x0; x <= s.x1; x++) {
        const i = y * W + x;
        if (owner[i] !== id) continue;
        const p = ((y - s.y0) * w + (x - s.x0)) * 4;
        if (crack[i]) pixels.set([255, 255, 255, 255], p);
        else pixels.set(band.subarray(i * 4, i * 4 + 4), p);
      }
    }
    const canvas = dotCanvas("shard", w, h, pixels, dot, s.x0, s.y0);
    const dx = s.sx / s.n - struck[0], dy = s.sy / s.n - struck[1];
    const far = Math.hypot(dx, dy);
    const [ux, uy] = far > .5 ? [dx / far, dy / far] : [0, -1];
    const near = Math.max(0, 1 - far / 90);
    const travel = 40 + 40 * random() + 50 * near;
    const props = {
      "--dx": px(ux * travel), "--dy": px(uy * travel * 1.8), "--up": px(6 + 14 * random()), "--fall": px(28 + 40 * random()),
      "--r": `${((random() - .5) * (50 + 130 * near)).toFixed(1)}deg`, "--s": (1 + .5 * near * random()).toFixed(2),
      "--gx": px(Math.round(ux * (1 + 2 * near))), "--gy": px(Math.round(uy * (1 + 2 * near) * 1.4)),
    };
    for (const [k, v] of Object.entries(props)) canvas.style.setProperty(k, v);
    return canvas;
  });
}

// The cracks that run first: those within CRACK_REACH dots of the struck point, wider than high.
function firstCracks(W, H, { crack }, [sx, sy]) {
  const pixels = new Uint8ClampedArray(W * H * 4);
  for (let i = 0; i < W * H; i++) {
    const x = i % W, y = (i - x) / W;
    if (crack[i] && ((x - sx) / 1.6) ** 2 + (y - sy) ** 2 < CRACK_REACH ** 2) pixels.set([255, 255, 255, 255], i * 4);
  }
  return pixels;
}

// The burst on the struck word: a white diamond in a pale gold ring, long rays straight out (thick near the
// middle) and short ones on the diagonals.
function starPixels() {
  const R = STAR_REACH, n = 2 * R + 1;
  const white = [255, 255, 255, 255], gold = [...rgbOf("#ffe28a"), 255];
  const pixels = new Uint8ClampedArray(n * n * 4);
  for (let y = 0; y < n; y++) {
    for (let x = 0; x < n; x++) {
      const ax = Math.abs(x - R), ay = Math.abs(y - R), m = ax + ay;
      const ray = (ax === 0 || ay === 0) || (ax === 1 && ay <= R / 2.5) || (ay === 1 && ax <= R / 2.5) || (ax === ay && ax <= R / 2);
      if (m <= 3 || (m > 5 && ray)) pixels.set(white, (y * n + x) * 4);
      else if (m <= 5) pixels.set(gold, (y * n + x) * 4);
    }
  }
  return pixels;
}

// ---- the break ---------------------------------------------------------------------------------

// Lays the whole break in #shatter, which is shown and empty: the dimmed screen, the band (whole, its first
// cracks, its shards, the burst; when agreeing, whole and the burst only), the cut-in and the flash, each to be
// moved by shatter.css.
function layShatter(box, debateId, statement, fact, agree) {
  const stage = $("#stage").getBoundingClientRect();
  const dim = document.createElement("div");
  dim.className = "dim";
  const band = document.createElement("div");
  band.className = "band";
  const probe = document.createElement("i"); // one dot of the band, as shatter.css sizes it
  probe.className = "dot";
  band.append(probe);
  box.replaceChildren(dim, band);

  const measure = document.createElement("canvas").getContext("2d");
  measure.font = SHATTER_FONT;
  const advances = new Map();
  const advance = (ch) => {
    if (!advances.has(ch)) advances.set(ch, Math.round(measure.measureText(ch).width));
    return advances.get(ch);
  };
  const letters = bandLetters(statement, fact);
  const dotAt = (fit) => {
    band.style.setProperty("--band-fit", fit);
    return parseFloat(getComputedStyle(probe).width);
  };
  const linesAt = (dot) => bandLines(letters, Math.floor((stage.width - 2 * BAND_MARGIN) / dot), advance);
  let fit = 0;
  let dot = dotAt(fit);
  let lines = linesAt(dot);
  while (lines.length > BAND_MAX_LINES) {
    const smaller = dotAt(fit + 1);
    if (smaller === dot) {
      console.warn(`the broken statement takes ${lines.length} lines even at ${dot}px dots`, statement.id);
      break;
    }
    fit += 1;
    dot = smaller;
    lines = linesAt(dot);
  }
  band.style.setProperty("--band-fit", fit);

  const W = Math.ceil(stage.width * BAND_REACH / dot);
  const H = BAND_TOP.length + BAND_BOTTOM.length + 2 * BAND_PAD + lines.length * BAND_LINE;
  band.style.width = `${W * dot}px`;
  band.style.height = `${H * dot}px`;
  const { pixels, struck } = drawBand(W, H, lines);
  const star = dotCanvas("star", 2 * STAR_REACH + 1, 2 * STAR_REACH + 1, starPixels(), dot, struck[0] - STAR_REACH, struck[1] - STAR_REACH);
  if (agree) band.append(dotCanvas("whole", W, H, pixels, dot), star);
  else {
    const random = seededRandom(`${debateId}/${statement.id}/${fact}`);
    const broken = breakBand(W, H, shardSeeds(W, H, struck, random));
    band.append(...shardCanvases(W, H, pixels, broken, struck, dot, random), dotCanvas("whole", W, H, pixels, dot),
      dotCanvas("crack", W, H, firstCracks(W, H, broken, struck), dot), star);
  }

  const me = playerId();
  const cut = document.createElement("div");
  cut.className = "cut";
  cut.style.setProperty("--c", personColor(me));
  cut.innerHTML = `<div class="strip"></div><div class="who">${portraitBox(person(me), "bust", 1)}</div><b class="word">${agree ? AGREE_WORD : SHATTER_WORD}</b>`;
  const flash = document.createElement("div");
  flash.className = "flash";
  const burst = star.getBoundingClientRect();
  flash.style.setProperty("--fx", `${burst.left + burst.width / 2 - stage.left}px`);
  flash.style.setProperty("--fy", `${burst.top + burst.height / 2 - stage.top}px`);
  box.append(cut, flash);
}

// `beat` is the debate as it was when its last pick went in: its chain names the word that broke, or that the
// hypothesis agreed with bears out.
async function shatterStatement(beat) {
  const { statement: sid, fact } = beat.chain.keyword;
  const statement = beat.statements.find((s) => s.id === sid);
  if (!statement || !statement.segments.some((seg) => seg.fact === fact)) {
    throw new Error(`the broken word ${sid}/${fact} is not in the debate ${beat.id}`);
  }
  return shatterKeyword(beat.id, statement, fact, agreeing(beat.chain));
}

async function shatterKeyword(debateId, statement, fact, agree = false) {
  await document.fonts.load(SHATTER_FONT);
  const box = $("#shatter");
  await inTalk(async () => {
    if (skipping) return;
    box.hidden = false;
    box.classList.toggle("agree", agree);
    layShatter(box, debateId, statement, fact, agree);
    playShatterSfx(agree);
    if (reducedMotion()) return pauseFor(SHATTER_STILL_MS);
    box.classList.add("run");
    return untilSkipped((done) => {
      const end = (ev) => { if (ev.target === box && ev.animationName === "shatter-life") done(); };
      box.addEventListener("animationend", end);
      return () => {
        box.removeEventListener("animationend", end);
        stopShatterSfx();
      };
    });
  });
  stopShatterSfx();
  box.hidden = true;
  box.classList.remove("run", "agree");
  box.replaceChildren();
}
