// The opening at the table, then the cards dealt over the table during play. The cards themselves are
// printed by cards.js; evidence is not dealt in the opening, as the player finds it on the board in the
// investigation that follows (investigation.js).
//
// The opening plays the server's table setting (state.table_setting.steps) in order: each step is a
// move at the table, then the lines the cast say over it in the dialogue box, which the table keeps room
// for at its foot (#stage.at-table), with whoever is speaking standing beside the table or on the box
// (opening.css). A step's move at the table is made with nobody standing there. A pack with a box of its
// own (gamebox.js) has the game come out of it: the box is set down closed for the welcome, opened and
// pushed to the side of the table for the board, and every card of the steps after comes out of it.
//   welcome   the host gathers the table and names the game, over the bare table or the closed box
//   board     the board unfolds
//   scenario  the scenario card is dealt and turned face up
//   roles     the player's role card rises face down and glows until tapped, then shows their citizen
//             role. The other participants' cards stay face down until the role reveal.
//   timeline  the scenario card lies face up in the middle of the table again while the host goes over the
//             night on its timeline and the table says what the case plants there
//   win       how to win and what a wrong answer costs, said over the table as it is
//   start     the host starts the role-play before the table is cleared
// A step with no lines waits for a tap instead. The whole opening is one talk: skipping it (skip.js)
// leaves the table at once, and the investigation follows; the lines of the steps passed over go into
// the talk log (log.js) as skipped. A move of the box under way ends where it would have ended.
const OPENING_GUARD_MS = 450;
const BOARD_MS = 900; // the board's unfold (opening.css)
const CARD_MS = 1100; // a card dealt and turned face up
const TURN_MS = 650; // a card already on the table turned face up
const REVEAL_MS = 1200; // the player's role card turning over in its burst of light

// A card comes in from above the table and lands, or comes out of a point (a pile on the board, the box) and
// grows to its place, and one dealt face down turns face up once it is nearly down. The script plays these
// moves, and opening.css .flip holds only how a card lies after them:
// a row too many for the table is shown in pages (pages.js), which take the other pages' cards out of the
// layout, and a CSS animation starts over whenever its card comes back, so a page turned back would deal
// its cards and turn them again. A move played here runs once, in its own time, whether its card is in
// view or not, and a card whose page comes up later lies as it was left.
const DEAL_FROM = "translateY(-40dvh) rotate(-12deg) scale(.8)";
const DEAL_OUT = "rotate(-8deg) scale(.18)"; // a card the size it comes out of a point at
const DEAL_MOVE = { duration: 550, easing: "ease-out" };
const TURN_MOVE = { duration: 600, easing: "ease", fill: "backwards" };
const TURN_AFTER_MS = 450; // a card dealt face down turns this long after its deal starts

// A card dealt face down and turned over once it lands. `cls`: "shown" deals it face up, "held" keeps it
// face down until it is turned (turnCard); `delay` holds its deal back, so a row comes in one card after
// another.
function openingCard(front, back, { cls = "", delay = 0 } = {}) {
  return `<div class="flip ${cls}" data-delay="${delay}">` +
    `<div class="inner"><div class="face back">${back}</div><div class="face front">${front}</div></div></div>`;
}

// Lays `html` on the table, sized to it, and deals its cards: out of `from` (a point on screen) or from above.
async function lay(box, html, from = null) {
  box.querySelector(".stage").innerHTML = html;
  box.hidden = false;
  await fitTable(box);
  requestAnimationFrame(() => dealCards([...box.querySelectorAll(".flip")], from));
}

// A card found in a pile, or taken out of the box, comes out of that point (`from`) instead of from above,
// each card from its own place on the table. A card waiting for its deal is held back unseen where it will
// lie, not in the pose it comes in from: the table is measured again as the screen settles (fitTable),
// and pages.js finds pages by how far the cards reach, which the pose would change.
function dealCards(cards, from = null) {
  for (const card of cards) {
    card.classList.add("dealt");
    if (reducedMotion()) continue;
    const delay = Number(card.dataset.delay);
    const at = card.getBoundingClientRect();
    const pose = from ? `translate(${from.x - at.left - at.width / 2}px, ${from.y - at.top - at.height / 2}px) ${DEAL_OUT}` : DEAL_FROM;
    card.animate([{ opacity: 0 }, { opacity: 1 }], { ...DEAL_MOVE, delay, fill: "backwards" });
    card.animate([{ transform: pose }, { transform: "none" }], { ...DEAL_MOVE, delay });
    if (!card.matches(".shown, .held")) turnMove(card, delay + TURN_AFTER_MS);
  }
}

function turnMove(card, delay = 0) {
  if (reducedMotion()) return;
  card.querySelector(".inner").animate([{ transform: "none" }, { transform: "rotateY(180deg)" }], { ...TURN_MOVE, delay });
}

// Turns a held card of a row face up, on the page that holds it. Once the table turns a row's cards one
// by one (the role cards at the end), the row is "turning": its page
// follows the card turned, and a tap moves the table on instead of showing the next page (openingTap).
function turnCard(row, card) {
  row.classList.add("turning");
  if (card.hidden) pageList(row, { room: row.closest(".stage"), start: card });
  card.classList.add("turned");
  turnMove(card);
}

// A step that lays cards on the table and waits for the player's tap.
async function dealt(box, html, from = null) {
  await lay(box, html, from);
  await openingTap(box);
}

// The cards on the table are sized to the room the stage has under any caption: the largest card size
// that shows every card at once (cards.js fitCards). A set too many for any size is turned in pages
// (pages.js), and a tap on a set just dealt then shows the next page before it moves the table on (a set
// the table turns card by card follows the card turned instead, turnCard); a resize keeps the page
// that holds the first card shown. The page turner sits in the top corner across from the settings
// buttons, so the pages keep all the stage's height. The board is the largest that fits the stage.
// Measured in the dot font, and again when the screen changes size.
async function fitTable(box) {
  await document.fonts.ready;
  const stage = box.querySelector(".stage");
  const board = stage.querySelector(".op-board");
  if (!box.hidden && board) {
    const pad = parseFloat(getComputedStyle(board).paddingLeft) * 2;
    const aspect = state.board.width / state.board.height;
    board.style.width = `${Math.floor(Math.min(980, stage.clientWidth - pad, (stage.clientHeight - pad) * aspect) + pad)}px`;
  }
  const row = stage.querySelector(".op-row, .role-draw");
  if (box.hidden || !row) return;
  const gap = parseFloat(getComputedStyle(stage).rowGap) || 0;
  const above = [...stage.children].filter((el) => el !== row && !el.matches(".pages"));
  const room = { w: stage.clientWidth, h: stage.clientHeight - above.reduce((sum, el) => sum + el.offsetHeight + gap, 0) };
  const first = [...row.children].find((card) => !card.hidden);
  for (const card of row.children) card.hidden = false; // every card is measured; pageList pages them again
  // Full-text cards dealt on the table keep at least their normal readable width (fit 0..1 = 250px) and
  // paginate cleanly instead of shrinking into narrow strips on phones.
  const opts = row.matches(".op-row:not(.role-spread)") ? { maxFit: 2 } : {};
  if (!fitCards(stage, row, room, opts) && !row.matches(".op-row")) console.warn("the card does not fit the table even at its smallest");
  if (row.matches(".op-row")) pageList(row, { room: stage, start: first || 0 });
}
new ResizeObserver(() => fitTable(document.getElementById("opening"))).observe(document.getElementById("opening"));

// A tap on the table, once the tap that laid it is past. On a paged row just dealt a tap shows the next
// page first, so no card is passed over unseen; a turning row (turnCard) is on the page of the card just
// turned, and a tap there moves the table on to the next card. The blinking marker at the table's foot
// (the dialogue box's, drawn bigger) shows only while a tap is awaited. A skip ends the wait too.
function openingTap(box) {
  const shownAt = performance.now();
  box.classList.add("waits");
  return untilSkipped((done) => {
    box.onclick = () => {
      if (performance.now() - shownAt < OPENING_GUARD_MS) return;
      const row = box.querySelector(".op-row");
      if (row && !row.classList.contains("turning") && turnPage(row, 1)) return;
      done();
    };
    return () => { box.onclick = null; box.classList.remove("waits"); };
  });
}

// Lets a move at the table play out before its lines; at once without motion.
function settle(ms) {
  return reducedMotion() ? Promise.resolve() : pauseFor(ms);
}

// ---- the steps ------------------------------------------------------------------------------------

// The board and the player's own role card stand in the middle of the stage, and come out of the box
// (`out`: the box's offset from there, gamebox.js fromBoxToStage) where there is one.
const outOf = (out) => (out ? ` style="--out: ${out}"` : "");
const boardHtml = (s, out = null) =>
  `<div class="op-board px${out ? " out" : ""}"${outOf(out)}>${renderBoard(s.board, s.scene.place_id)}</div>`;
const scenarioHtml = (s) => `<div class="op-row">${openingCard(scenarioCard(s), cardBack("scn", s, "big"))}</div>`;
// The scenario card laid in the middle of the table again, face up, for the host to go over its timeline.
const timelineHtml = (s) => `<div class="op-row">${openingCard(scenarioCard(s), cardBack("scn", s, "big"), { cls: "shown" })}</div>`;

function rolesHtml(s) {
  const me = s.player.id;
  const card = openingCard(roleCard(s, me, s.player.role), cardBack("role", s), { cls: "shown" });
  return `<div class="op-row">${card}</div>`;
}

// The player's own role is drawn like a prize card: it rises from the deck face down and glows until
// tapped, then turns over full-size with a flash, light rays and a shine across the art.
async function drawRoles(s, box) {
  await lay(box, `<div class="role-draw"><div class="rays" aria-hidden="true"></div><div class="flash" aria-hidden="true"></div>` +
    `<div class="big-card"${outOf(fromBoxToStage(box))}><div class="inner"><div class="face back">${cardBack("role", s, "big")}</div>` +
    `<div class="face front">${roleCard(s, s.player.id, s.player.role, true)}</div></div></div></div>`);
  if (!reducedMotion()) await openingTap(box);
  if (skipping) return;
  box.querySelector(".role-draw").classList.add("revealed");
  await settle(REVEAL_MS);
  if (skipping) return;
  await lay(box, rolesHtml(s), boxMouth());
  await settle(CARD_MS);
}

const keepOpeningTable = async (_s, box) => { box.hidden = false; };
const TABLE_STEPS = {
  welcome: async (s, box) => { box.querySelector(".stage").innerHTML = ""; box.hidden = false; await setBoxOnTable(s); },
  board: async (s, box) => {
    await openBox(s);
    await lay(box, boardHtml(s, fromBoxToStage(box)));
    await settle(BOARD_MS);
  },
  scenario: async (s, box) => { await lay(box, scenarioHtml(s), boxMouth()); await settle(CARD_MS); },
  roles: drawRoles,
  timeline: async (s, box) => { await lay(box, timelineHtml(s)); await settle(CARD_MS); },
  win: keepOpeningTable,
  start: keepOpeningTable,
};

async function playOpeningLines(step, box) {
  if (skipping) logSkipped(step.lines);
  else if (step.lines.length) await playLines(step.lines);
  else await openingTap(box);
}

async function playOpening(s, { from = 0, playStep = playOpeningLines } = {}) {
  const box = document.getElementById("opening");
  $("#stage").classList.add("at-table");
  const steps = s.table_setting.steps.slice(from);
  try {
    await inTalk(async () => {
      if (from > 0 && !skipping) {
        await standBox(s, steps[0].kind === "board" ? "center" : "side");
        if (["win", "start"].includes(steps[0].kind)) await lay(box, rolesHtml(s));
      }
      for (const step of steps) {
        if (step.before?.length) await playOpeningLines({ lines: step.before }, box);
        if (!skipping) {
          if (!TABLE_STEPS[step.kind]) throw new Error(`unknown table setting step ${step.kind}`);
          showPortrait(null);
          await TABLE_STEPS[step.kind](s, box, step);
        }
        await playStep(step, box);
      }
    });
  } finally {
    box.hidden = true;
    await standBox(s, null);
    $("#stage").classList.remove("at-table");
  }
}

// Lays one step's table at once and starts its lines (headless screenshots of a single step).
async function showOpeningStep(s, index) {
  const box = document.getElementById("opening");
  const steps = s.table_setting.steps;
  const step = steps[index];
  $("#stage").classList.add("at-table");
  playLines(step.lines);
  box.hidden = false;
  await standBox(s, step.kind === "welcome" ? "center" : "side");
  const html = { welcome: () => "", board: boardHtml, scenario: scenarioHtml, roles: rolesHtml, timeline: timelineHtml,
    win: () => "", start: rolesHtml }[step.kind];
  if (!html) throw new Error(`unknown table setting step ${step.kind}`);
  await lay(box, html(s));
}

// When the game ends the members turn their role cards over in turn and show the notes on the back
// (memoCard; docs/question-chain-design.md "극중 보드게임의 구성"). The cards lie in the order they were
// dealt at the table; the written backs turn first, in that order, each waiting for a tap, and the blank
// ones turn together last, so the reveal does not open on an empty card. Then
// the table talks over the turned cards (state.reveal), the table keeping room for the dialogue box as in
// the opening. The two faces of a card stack (opening.css .flip.stack), so a card is as tall as the taller
// of its role and its notes. Each back's notes go into the talk log as it turns. The game's own box, if it has
// one, is back at the side of the table, open, where it was pushed in the opening.
async function revealRoles(s) {
  const box = document.getElementById("opening");
  const talking = s.reveal.length > 0;
  if (talking) $("#stage").classList.add("at-table"); // before the cards are laid, so they are sized clear of the box
  box.hidden = false;
  await standBox(s, "side");
  const me = s.player.id;
  const order = [me, ...Object.keys(s.cast).filter((id) => id !== me)];
  const roles = order.map((id) => s.roles.find((r) => r.person === id)).filter(Boolean);
  if (roles.length !== s.roles.length) throw new Error("a role card is turned over for someone not at the table");
  const hasMemos = roles.some((r) => r.memo.length);
  await lay(box, `<div class="op-row${hasMemos ? "" : " role-spread"}">` + roles.map((r, i) => {
    const face = roleCard(s, r.person, r.role);
    const delay = i * 160;
    return hasMemos
      ? openingCard(memoCard(s, r), face, { cls: "held stack", delay })
      : openingCard(face, cardBack("role", s), { cls: "stack", delay });
  }).join("") + `</div>`);
  if (!hasMemos) {
    await settle(CARD_MS + Math.max(0, roles.length - 1) * 160);
    if (!talking) await openingTap(box);
  } else {
    await settle(CARD_MS);
    const row = box.querySelector(".op-row");
    const cards = [...row.children];
    const turn = (i) => turnCard(row, cards[i]);
    for (const [i, role] of roles.entries()) {
      if (!role.memo.length) continue;
      turn(i);
      logMemo(role.person, role.memo);
      await settle(TURN_MS);
      await openingTap(box);
    }
    const blank = roles.flatMap((role, i) => (role.memo.length ? [] : [i]));
    if (blank.length) {
      blank.forEach(turn);
      await settle(TURN_MS);
      if (!talking) await openingTap(box);
    }
  }
  if (talking) {
    showPortrait(null);
    await playLines(s.reveal);
    $("#stage").classList.remove("at-table");
  }
  box.hidden = true;
  await standBox(s, null);
}

// A new round of the trial is a card turned over on the table.
async function drawRoundCard(phase) {
  if (skipping) return;
  const box = document.getElementById("opening");
  await dealt(box, `<div class="op-row">${openingCard(roundCard(state, phase), cardBack("round", state))}</div>`);
  box.hidden = true;
}

// Cards found during play are dealt over the table: from where they were found (a pile on the
// board, `from`: its centre on screen and its name, set over the cards) or from above, and turned
// face up; a card that comes out of the notebook (`from` the notebook button, `up`) comes face up
// and nameless. `faces` are [front, back] per card; `leave` takes them off the table after the tap. With
// `talk` (runs of lines, each over the card at `at`) the cast talk over the cards while they lie face
// up, the table keeping room for the dialogue box as in the opening and turning to the page of the card
// being talked over; the last line's tap takes the cards off, and a skip passes over the talk (into the
// talk log as skipped, log.js).
async function dealOverTable(faces, from, leave, talk = []) {
  const box = document.getElementById("opening");
  box.classList.add("over-table");
  const talking = talk.length > 0 && !skipping;
  if (talking) $("#stage").classList.add("at-table"); // before the cards are laid, so they are sized clear of the box
  const name = from && from.name ? `<p class="op-caption">${esc(from.name)}</p>` : "";
  const cls = from && from.up ? "shown" : "";
  const html = `${name}<div class="op-row">` + faces.map(([front, back], i) =>
    openingCard(front, back, { cls, delay: 120 + i * 200 })).join("") + `</div>`;
  if (talking) {
    await lay(box, html, from);
    await settle(CARD_MS + 200 * (faces.length - 1));
    const row = box.querySelector(".op-row");
    const laid = [...row.children];
    for (const { at, lines } of talk) {
      if (skipping) {
        logSkipped(lines);
        continue;
      }
      if (laid[at] && laid[at].hidden) pageList(row, { room: box.querySelector(".stage"), start: laid[at] });
      await playLines(lines);
    }
    $("#stage").classList.remove("at-table");
  } else await dealt(box, html, from);
  await leave(box);
  box.hidden = true;
  box.classList.remove("over-table");
}

// Entries enter the notebook: after the tap, or after the talk over them (`lines`, each naming the card
// it is said over by `evidence`), they fly into the notebook emblem. Records share the evidence back.
// While the talk before them is skipped they go straight in, and their talk into the talk log as skipped.
function drawEntries(cards, from = null, lines = [], { markNew = false } = {}) {
  const newIds = cards.map((e) => e.id);
  if (skipping) {
    logSkipped(lines);
    return pulseEmblem(newIds);
  }
  const talk = [];
  for (const line of lines) {
    const at = cards.findIndex((e) => e.id === line.evidence);
    if (talk.length && talk[talk.length - 1].at === at) talk[talk.length - 1].lines.push(line);
    else talk.push({ at, lines: [line] });
  }
  return dealOverTable(cards.map((e) => [entryCard(state, e), cardBack("ev", state)]), from,
    (box) => flyIntoNotebook(box, markNew ? newIds : []), talk);
}

// An empty pile still turns over one card, printed only with the miss. It names nothing, so it is
// not filed in the notebook: after the tap it simply leaves the table.
function drawDud(from) {
  return dealOverTable([[missCard(), cardBack("ev", state)]], from, async () => {});
}

async function flyIntoNotebook(box, newIds = []) {
  const cards = [...box.querySelectorAll(".flip")];
  if (!reducedMotion()) {
    const to = document.getElementById("emblem").getBoundingClientRect();
    const tx = to.left + to.width / 2, ty = to.top + to.height / 2;
    box.querySelector(".op-caption")?.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 250, fill: "forwards" });
    await Promise.all(cards.map((card, i) => {
      const r = card.getBoundingClientRect();
      const dx = tx - (r.left + r.width / 2), dy = ty - (r.top + r.height / 2);
      return card.animate([{ transform: "none", opacity: 1 },
        { transform: `translate(${dx}px, ${dy}px) scale(.12) rotate(-10deg)`, opacity: .4 }],
      { duration: 520, delay: i * 80, easing: "cubic-bezier(.55,0,.8,.45)", fill: "forwards" }).finished;
    }));
  }
  pulseEmblem(newIds);
}
