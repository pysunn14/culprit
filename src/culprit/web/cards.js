// Every card front is printed from one template, after the plain cards of a social deduction board game:
// the card's name underlined at the top left, its picture large in the middle with nothing round it, and
// a few words at the foot, all on the one dark ground every front shares inside a heavy dark edge. The
// type of a card is not printed: what it shows tells it apart. A back shows the type's pattern, a
// medallion with its emblem and the type's name. Text stays on the font's 15px grid; the pictures are
// drawn in dots of the card's own size (cards.css), so they keep their look at any card size.

async function loadCardFront({ card_front: front, card_back: back }) {
  if (!front) return;
  const root = document.documentElement;
  const ready = [sourceImage(front.image).decode()];
  if (back) {
    const reverse = sourceImage(back);
    ready.push(reverse.decode().then(() => {
      // Printed backs fill the card. Use that same source-dot grid even if the front
      // is cut from a smaller tile with just enough pixels for its nine slices.
      root.style.setProperty("--card-back-cols", reverse.naturalWidth);
      root.style.setProperty("--card-back-rows", reverse.naturalHeight);
    }));
  }
  await Promise.all(ready);
  root.style.setProperty("--card-front-image", `url("${front.image}")`);
  root.style.setProperty("--card-front-slice", front.slice);
  root.dataset.cardFront = back ? "printed" : "";
}

// One card front. `type` (scn, role, ev, round) picks how the picture is laid out; `name`, `art` and
// `text` are HTML, and a card with no `text` gives the picture the room.
function cardFront(type, { name, art, text = "", cls = "" }) {
  return `<div class="gcard front t-${type} ${cls}"><div class="name">${name}</div><div class="art">${art}</div>` +
    (text ? `<div class="text">${text}</div>` : "") + `</div>`;
}

const CARD_BACK_LABEL = { scn: "시나리오", role: "역할", ev: "증거", round: "라운드" };

function cardBack(type, s, cls = "") {
  // The back the pack prints itself (s.card_back): its picture fills the whole back. The pack makes the choice,
  // not a substitute: a pack without one keeps the back its type always drew, so no fallback stands in for a
  // picture the pack meant to give.
  if (s.card_back)
    return `<div class="gcard back printed t-${type} ${cls}"><img class="picture" src="${s.card_back}" alt=""></div>`;
  const corners = [0, 1, 2, 3].map((i) => `<i class="c${i}">${sprite("corner")}</i>`).join("");
  return `<div class="gcard back t-${type} ${cls}"><div class="field">${corners}${sprite(`back-${type}`)}` +
    `<div class="plate">${CARD_BACK_LABEL[type]}</div></div></div>`;
}

// ---- the cards -------------------------------------------------------------------------------------

function scenarioCard(s) {
  const art = s.scenario_art ? pixImg(s.scenario_art, 32) : dotSprite(boardSlice(s.board, s.scene.place_id, 24, 17));
  return cardFront("scn", {
    name: esc(s.title), cls: "big", art,
    text: timelineListHtml(s.timeline),
  });
}

function timelineListHtml(timeline) {
  if (!timeline.length) return "";
  return `<ol class="timeline">${timeline.map((slot) => `<li>${slotHtml(slot)}</li>`).join("")}</ol>`;
}

// A role card: the member's bust standing on the role it prints. The player's own role is drawn big
// (opening.js); its bust takes more dots.
const SECRET_ROLE_LABEL = { citizen: "시민", murderer: "살인자", thief: "도둑" };
function roleCard(s, id, role, big = false) {
  const p = s.cast[id];
  return cardFront("role", {
    name: esc(p.name), cls: big ? "big" : "", art: portraitBox(p, "bust", big ? [84, 66] : [72, 56]),
    text: SECRET_ROLE_LABEL[role],
  });
}

// The back of a role card as the end of the game turns it over: the notes its member wrote there, in
// their own words and nothing else, on a sheet laid over the back's pattern. A blank memo uses the plain back.
function memoCard(s, role) {
  if (!role.memo.length) return cardBack("role", s);
  const corners = [0, 1, 2, 3].map((i) => `<i class="c${i}">${sprite("corner")}</i>`).join("");
  return `<div class="gcard back t-role memo"><div class="field">${corners}<div class="sheet">` +
    role.memo.map((line) => `<p>${richHtml(line.text)}</p>`).join("") + `</div></div></div>`;
}

// The picture of an entry: an item's art, the room lit on the board, a person's head, or the speaker's
// face beside a speech bubble. An item's art is redrawn 26 cells square, each cell two of the picture's dots.
function entryArt(s, e) {
  if (e.kind === "place") return e.subject ? dotSprite(boardSlice(s.board, e.subject, 36, 26)) : sprite("door", "x4");
  if (e.kind === "person") return portraitBox(person(e.subject), "head", 52);
  if (e.kind === "record") return `${e.speaker ? faceToken(e.speaker, 40) : ""}${sprite("record-bubble")}`;
  return e.image ? pixImg(e.image, 26) : sprite("box", "x4");
}

// What an entry says: what was seen, then a line for each thing a question taught about it (ask.js),
// set apart in the ink of a note written in later. `fresh` is the line just added, which writes itself in.
// An entry handed over with an answer (the cards a pile turns up, the records a beat files) is new to the
// notebook and comes without notes; the notebook's own entries (state.evidence) always carry them.
function entryText(e, fresh = null) {
  return `<p>${esc(e.description)}</p>` + (e.notes || []).map((n) =>
    `<p class="note${n.text === fresh ? " fresh" : ""}">${richHtml(n.text)}</p>`).join("");
}

function entryCard(s, e, fresh = null, { art = entryArt(s, e) } = {}) {
  return cardFront("ev", { name: esc(e.name), cls: `k-${e.kind}`, art, text: entryText(e, fresh) });
}

// A pile turned up empty: an evidence card printed only with the miss and the outline of a card that is not there.
function missCard() {
  return cardFront("ev", { name: "허탕", cls: "miss", art: sprite("miss-slot") });
}

// A round card: the round's picture over a pip for each round of the trial, lit up to this one.
function roundCard(s, phase) {
  const at = s.phases.indexOf(phase);
  const pips = s.phases.map((_, i) => sprite(i <= at ? "pip-on" : "pip-off")).join("");
  return cardFront("round", { name: esc(ROUNDS[phase]), art: `${sprite(`round-${phase}`, "x2")}<div class="pips">${pips}</div>` });
}

// ---- fitting a set of cards to the room ------------------------------------------------------------

const CARD_FITS = 4; // the sizes in cards.css [data-fit]: 0 to 3 from the largest down

// Sets the cards in `row` (its children in the flow) at the largest size that shows them all in `room`
// ({w, h}), on as few rows as that size needs: a bigger card on two rows reads better than a small one
// on one. Each size is measured at its rendered dimensions. The size goes on `scope` as
// data-fit and the row is narrowed to its columns, so the cards wrap evenly. When no size shows them
// all, the size that shows the most at once is set and false returned, for the caller to page the row;
// when no size shows even one, the shortest card is set, which is cut the least.
// `maxFit` caps how small cards are allowed to shrink (e.g. full-text cards dealt on the table keep a readable
// width and page one per screen on narrow phones instead of squeezing two narrow strips side by side).
function fitCards(scope, row, room, { maxFit = CARD_FITS } = {}) {
  const cards = [...row.children].filter((el) => !/absolute|fixed/.test(getComputedStyle(el).position));
  if (!cards.length) return true;
  const measure = (limit) => {
    const sizes = [];
    for (let fit = 0; fit < limit; fit++) {
      scope.dataset.fit = fit;
      row.style.maxWidth = "";
      const style = getComputedStyle(row);
      const size = { fit, gapX: parseFloat(style.columnGap) || 0, gapY: parseFloat(style.rowGap) || 0,
        padX: parseFloat(style.paddingLeft) + parseFloat(style.paddingRight),
        padY: parseFloat(style.paddingTop) + parseFloat(style.paddingBottom),
        w: Math.max(...cards.map((c) => c.offsetWidth)), h: Math.max(...cards.map((c) => c.offsetHeight)) };
      size.cols = Math.floor((room.w - size.padX + size.gapX) / (size.w + size.gapX));
      size.rows = Math.floor((room.h - size.padY + size.gapY) / (size.h + size.gapY));
      sizes.push(size);
      for (let rows = 1; rows <= Math.min(size.rows, cards.length); rows++) {
        const cols = Math.ceil(cards.length / rows);
        if (cols <= size.cols) return { exact: { size, cols }, sizes };
      }
    }
    return { exact: null, sizes };
  };
  let result = measure(Math.min(maxFit, CARD_FITS));
  // If even 1 card could not fit within maxFit (very narrow/short screen), fall back to smaller steps.
  if (!result.exact && !result.sizes.some((s) => s.cols > 0 && s.rows > 0) && maxFit < CARD_FITS) {
    result = measure(CARD_FITS);
  }
  if (result.exact) {
    setCardSize(scope, row, result.exact.size, result.exact.cols);
    return true;
  }
  const sizes = result.sizes;
  const shown = (size) => Math.max(0, size.cols) * Math.max(0, size.rows);
  const narrow = sizes.filter((size) => size.cols > 0);
  const best = sizes.some(shown) ? sizes.reduce((a, b) => (shown(b) > shown(a) ? b : a))
    : (narrow.length ? narrow : sizes).reduce((a, b) => (b.h < a.h ? b : a));
  setCardSize(scope, row, best, Math.max(1, Math.min(best.cols, cards.length)));
  return false;
}

function setCardSize(scope, row, size, cols) {
  scope.dataset.fit = size.fit;
  row.style.maxWidth = `${Math.ceil(cols * size.w + (cols - 1) * size.gapX + size.padX)}px`;
  for (const card of row.querySelectorAll(".gcard.front")) {
    card.classList.remove("tight");
    const text = card.querySelector(".text");
    if (card.scrollHeight > card.clientHeight || (text && text.scrollHeight > text.clientHeight)) {
      card.classList.add("tight");
    }
  }
}
