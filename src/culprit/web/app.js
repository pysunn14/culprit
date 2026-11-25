// Thin view over the trial engine. Verdicts, beats and remaining time all come from
// /api/state; the local clock only interpolates between polls so the timer runs smoothly.
// Story moments (splashes, proof cards, dialogue) are awaited in sequence and advance on
// the player's tap, so nothing important can flash past unread.
// The game runs title (title.js) -> opening at the table (opening.js) -> investigation
// (investigation.js) -> trial. The HUD pieces live in hud.js, the debate loop in debate.js, its rebuttal
// chains in chain.js and its questions in ask.js, the statement a chain breaks shattering in shatter.js,
// the lines and talk scenes between screens in talk.js, what a line brings up drawn on a small board
// beside them in aid.js, skipping them in skip.js, moving them on by
// themselves in auto.js, the notebook in dossier.js, the talk
// log in log.js, the music and its mute switch in music.js, every card in cards.js, every dot sprite in
// pixel.js and cardart.js, and keyboard play (which only presses what a tap would) in keys.js.
const BEAT_SPLASH = { debate: "논의 개시", choice: "추리", evidence: "증거 제시", person: "인물 지목", reconstruct: "사건 재구성",
  accuse: "범인 지목" };
// A debate is solved by its chain's last pick, and the statement it broke shatters instead (shatter.js).
const SOLVED_SPLASH = { choice: "정답!", evidence: "제시!", person: "정답!", reconstruct: "재구성 완료!", accuse: "고발!" };
const TAP_GUARD_MS = 350; // ignore the tail of the tap that opened a new screen

let state = null;
let receivedAt = 0;
let mode = "start"; // start | investigate | trial | scene | done
let renderedBeat = null;
let shownRound = null;
let pending = null;
let pendingCard = null;

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function api(path, body) {
  const init = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const res = await fetch(path, init);
  return res.json();
}

function accept(next) { state = next; receivedAt = performance.now(); }

async function poll() {
  if (mode === "start" || mode === "done" || storyBusy) return;
  const before = state;
  const next = await api("/api/state");
  if (before.format === "story" && (storyBusy || state !== before)) return;
  accept(next);
  const story = state.format === "story";
  if (story ? state.finished : mode === "trial" && state.status !== "running") return finish();
  if (!story && mode === "trial" && state.beat && state.beat.id !== renderedBeat) renderBeat();
  renderTrack();
}

// The engine pauses the clock for cut-scenes; the view asks for it and only resumes once
// the player can act again, so reading dialogue never costs time.
async function pauseClock() {
  if (state && state.status === "running" && !state.paused) accept(await api("/api/pause", {}));
}

async function resumeClock() {
  if (state && state.paused) accept(await api("/api/resume", {}));
}

// ---- awaited story moments ---------------------------------------------------

// `more` is asked first on every tap; while it has more to show (the next page), the tap is its.
function tapOnce(el, more = () => false) {
  const shownAt = performance.now();
  return new Promise((resolve) => {
    el.onclick = () => {
      if (performance.now() - shownAt < TAP_GUARD_MS || more()) return;
      el.onclick = null;
      resolve();
    };
  });
}

async function splash(text, kind = "title", ms = 1500) {
  const el = $("#flash");
  el.className = kind;
  el.textContent = text;
  el.hidden = false;
  await wait(ms);
  el.hidden = true;
}

function showEvidenceSplash() {
  clearStage();
  return splash(BEAT_SPLASH.evidence);
}

async function sheet(title, evidence) {
  const box = $("#sheet");
  const list = $("#sheet .list");
  $("#sheet h2").textContent = title;
  $("#sheet h2").hidden = !title;
  list.innerHTML = evidence.map((e) =>
    `<div class="ev"><span class="art">${entryIcon(e, 32)}</span><div><b>${esc(e.name)}</b>${entryText(e)}</div></div>`).join("");
  box.hidden = false;
  pageList(list, { room: box });
  await tapOnce(box, () => turnPage(list, 1));
  box.hidden = true;
}

// ---- beats -------------------------------------------------------------------

function clearStage() {
  stopCycle();
  hideRebuttals();
  closeBubble();
  $("#panel").hidden = true; // shown again only while a debate's statements are on screen
  $("#statement").replaceChildren();
  $("#speaker").hidden = true;
  $("#pager").replaceChildren();
  $("#choices").hidden = true;
  $("#choices").classList.remove("card-hand");
  delete $("#choices").dataset.fit;
  $("#choices .list").style.maxWidth = "";
  $("#choices .chainbar").hidden = true;
  $("#choices .head").hidden = true;
  $("#banner").hidden = true;
}

async function enterBeat() {
  if (state.status !== "running") return finish();
  mode = "scene";
  clearStage();
  await pauseClock();
  renderTrack();
  const beat = state.beat;
  logBeat(beat);
  // A new round opens with the interlude that sums up the last one, then its card. A choice no debate
  // leads into has the table put its options forward as hypotheses before the pick opens.
  // The interrogation's music starts on its card, once the interlude has cornered the culprit, and ends
  // with the round: the next round's interlude is back on the trial track.
  if (beat.phase !== shownRound) {
    shownRound = beat.phase;
    if (trialScene(beat.phase) === "trial") playScene("trial");
    await playLines(beat.interlude);
    playScene(trialScene(beat.phase));
    await drawRoundCard(beat.phase);
  }
  await playLines([...beat.bridge, ...beat.hypotheses]);
  await splash(BEAT_SPLASH[beat.type]);
  await renderBeat();
}

async function renderBeat() {
  const beat = state.beat;
  logBeat(beat);
  await resumeClock();
  reachedPick();
  mode = "trial";
  renderedBeat = beat.id;
  clearStage();
  renderTrack();
  showBanner(beat);
  if (beat.type === "debate") {
    stmtIndex = 0;
    cycleCount = 0;
    if (beat.chain) showChain();
    else showStatement();
  } else if (beat.type === "choice") {
    showPortrait(null);
    renderChoices(beat.options.map((o) => ({ key: o.fact, title: o.text })), (c) =>
      confirmAction("선택", c.title, { type: "choice", beat: beat.id, option: c.key }));
  } else if (beat.type === "reconstruct") {
    showPortrait(null);
    renderReconstruct(beat);
  } else if (beat.type === "evidence") {
    showPortrait(null);
    renderChoices(state.evidence.map((e) => ({ key: e.id, title: e.name, entry: e })),
      (c, btn) => confirmAction("제시", c.title, { type: "evidence", beat: beat.id, evidence: c.key }, btn, c.entry),
      { cards: true });
  } else if (beat.type === "person") {
    // The accusation's screen, headed by the player's thought saying whom to find, drawn as the dialogue box
    // draws a thought; a wrong person's scene ends on it again.
    showPortrait(null);
    renderChoices(suspectChoices(), (c) =>
      confirmAction("지목", c.title, { type: "person", beat: beat.id, person: c.key }),
    { head: beat.condition ? innerText(beat.condition.text) : "", thought: true });
  } else {
    showPortrait(null);
    renderChoices(suspectChoices(), (c) =>
      confirmAction("고발", c.title, { type: "accuse", beat: beat.id, person: c.key }));
  }
}

function suspectChoices() {
  return state.suspects.map((id) => ({ key: id, title: person(id).name, person: true }));
}

// Reconstruction: tap the event cards in the order they happened; tapping a placed card takes
// it and every card after it back. The cards stay on the page they were tapped on.
function renderReconstruct(beat) {
  const box = $("#choices");
  const list = $("#choices .list");
  let seq = [];
  let page = 0;
  const place = (next) => { seq = next; page = pageAt(list); draw(); };
  const draw = () => {
    box.classList.remove("persons");
    box.classList.add("recon");
    const cards = beat.cards.map((c) => {
      const btn = document.createElement("button");
      const at = seq.indexOf(c.fact);
      btn.className = at >= 0 ? "px paper choice placed" : "px paper choice";
      btn.innerHTML = `<span class="n">${at >= 0 ? at + 1 : ""}</span><div class="t">${esc(c.text)}</div>`;
      btn.onclick = () => place(at >= 0 ? seq.slice(0, at) : [...seq, c.fact]);
      return btn;
    });
    const bar = document.createElement("div");
    bar.className = "recon-bar";
    const reset = document.createElement("button");
    reset.className = "px";
    reset.textContent = "다시 놓기";
    reset.onclick = () => place([]);
    const done = document.createElement("button");
    done.className = "px red";
    done.textContent = "확정";
    done.disabled = seq.length !== beat.cards.length;
    done.onclick = () => confirmAction("재구성", "", { type: "reconstruct", beat: beat.id, order: seq });
    bar.append(reset, done);
    list.replaceChildren(...cards);
    box.querySelector(".recon-bar")?.remove();
    box.append(bar);
    box.hidden = false;
    pageList(list, { start: page, room: box });
  };
  draw();
}

// Back to the same beat after a wrong answer or between a chain's picks: a debate continues at the
// chain's step it is on, or else from the statement that was challenged.
async function resumeBeat() {
  if (state.beat.type !== "debate") return renderBeat();
  await resumeClock();
  reachedPick();
  mode = "trial";
  showBanner(state.beat);
  if (state.beat.chain) showChain();
  else showStatement();
}

// Fixed 5:7 hand card: title, big dot artwork, and compact kind/note footer (full text opens on tap).
function handCard(s, c) {
  const e = c.entry;
  const art = e ? entryArt(s, e) : sprite("quote", "x4");
  const kindLbl = e ? KIND_LABEL[e.kind] : "단서";
  const hasNote = e && e.notes && e.notes.length > 0;
  const foot = `<div class="card-foot"><span class="kind-lbl">${kindLbl}</span>${hasNote ? '<span class="note-dot" title="메모 있음"></span>' : ""}</div>`;
  return `<div class="gcard front t-ev${e ? ` k-${e.kind}` : ""}"><div class="name">${esc(c.title)}</div><div class="art">${art}</div>${foot}</div>`;
}

function fitCardHand() {
  const box = $("#choices");
  if (box.hidden || !box.classList.contains("card-hand")) return;
  const list = $("#choices .list");
  for (const child of list.children) child.hidden = false;
  fitCards(box, list, { w: box.clientWidth, h: list.clientHeight });
  pageList(list, { room: box });
}
addEventListener("resize", fitCardHand);

// `chain` is the rebuttal chain whose card step the choices are: its dots and the "질문" button (ask.js)
// go with them, and its question heads them; `head` is any other line heading them, a `thought` when it is
// someone thinking. When `cards` is true, each option is drawn as a fixed-size board-game card to pull and inspect.
function renderChoices(choices, onPick, { chain = null, head = chain ? chain.prompt : "", thought = false, cards = false } = {}) {
  const box = $("#choices");
  const list = $("#choices .list");
  drawSteps(box.querySelector(".steps"), chain);
  box.querySelector(".chainbar").hidden = !chain;
  box.querySelector(".chainbar .asks").replaceChildren(...(chain ? questionsOpener(0) : []));
  box.querySelector(".head").hidden = !head;
  box.querySelector(".head").classList.toggle("inner", thought);
  box.querySelector(".head").textContent = head;
  box.classList.toggle("persons", choices.some((c) => c.person));
  box.classList.toggle("card-hand", cards);
  box.classList.remove("recon");
  box.querySelector(".recon-bar")?.remove();
  delete box.dataset.fit;
  list.style.maxWidth = "";
  list.replaceChildren(...choices.map((c) => {
    const btn = document.createElement("button");
    if (cards) {
      btn.className = "choice ev-card";
      btn.setAttribute("aria-label", c.title);
      btn.innerHTML = handCard(state, c);
      btn.onpointerenter = (ev) => { if (ev.pointerType === "mouse") playSfx("cardHover"); };
      btn.onclick = () => { playSfx("pick"); onPick(c, btn); };
      return btn;
    }
    btn.className = "px paper choice";
    if (c.person) {
      btn.style.setProperty("--c", personColor(c.key));
      btn.innerHTML = `<span class="face">${faceToken(c.key, 32)}</span>`;
    } else if (c.icon) {
      btn.innerHTML = `<span class="art">${c.icon}</span>`;
    }
    const body = document.createElement("div");
    body.innerHTML = (c.tags ? `<div class="tags">${c.tags}</div>` : "") + `<div class="t">${esc(c.title)}</div>` +
      (c.desc ? `<div class="d">${esc(c.desc)}</div>` : "") +
      (c.notes || []).map((n) => `<div class="d note">${richHtml(n.text)}</div>`).join("");
    btn.append(body);
    btn.onclick = () => onPick(c, btn);
    return btn;
  }));
  box.hidden = false;
  if (cards) {
    fitCardHand();
    if (document.fonts.status !== "loaded") document.fonts.ready.then(fitCardHand);
  } else {
    pageList(list, { room: box });
  }
}

// ---- actions -----------------------------------------------------------------

// The bubble names what is about to be put forward (an option, an entry, a person); for a card pick it
// expands into a full card-inspect sheet (art, description, question notes) with the submit button.
function confirmAction(tag, body, action, cardBtn = null, entry = null) {
  if (pendingCard) pendingCard.classList.remove("picked");
  pending = action;
  pendingCard = cardBtn && cardBtn.classList.contains("ev-card") ? cardBtn : null;
  if (pendingCard) pendingCard.classList.add("picked");
  const bubble = $("#bubble");
  const bodyEl = $("#bubble .body");
  $("#bubble .tag").textContent = tag;
  if (pendingCard && entry) {
    bubble.classList.add("card-inspect");
    const notesHtml = (entry.notes || []).map((n) => `<p class="inspect-note">${richHtml(n.text)}</p>`).join("");
    bodyEl.innerHTML =
      `<div class="inspect-top">` +
        `<span class="inspect-art">${entryIcon(entry, 32)}</span>` +
        `<div class="inspect-meta"><div class="tags">${kindTag(entry)}</div><div class="inspect-title">${esc(body)}</div></div>` +
      `</div>` +
      `<p class="inspect-desc">${esc(entry.description)}</p>${notesHtml}`;
    bodyEl.hidden = false;
  } else {
    bubble.classList.remove("card-inspect");
    bodyEl.textContent = body;
    bodyEl.hidden = !body;
  }
  $("#bubble .go").textContent = pendingCard ? "카드 내기" : "지적한다";
  bubble.hidden = false;
}

function closeBubble() {
  const bubble = $("#bubble");
  bubble.hidden = true;
  bubble.classList.remove("card-inspect");
  if (pendingCard) pendingCard.classList.remove("picked");
  pending = null;
  pendingCard = null;
}

// The lines a right pick plays on the way to the next one. Before a quiz the last of them is the player
// breaking off (the quiz's `prompt`, docs/engine-contract.md), which the quiz holds in the dialogue box under its
// options (chain.js showQuiz), so it is left to the quiz to say.
function toNextPick(lines) {
  const chain = state.beat && state.beat.chain;
  if (!chain || chain.kind !== "quiz" || !chain.prompt) return lines;
  const last = lines[lines.length - 1];
  if (!last || last.text !== chain.prompt) {
    console.warn("the quiz's broken-off line is not the last line before it", chain.prompt, lines);
    return lines;
  }
  return lines.slice(0, -1);
}

async function submit(action) {
  const beat = state.beat; // the beat answered: once the answer is in, the state holds the next one
  const res = await api("/api/act", action);
  accept(res.state);
  if (res.result === "wrong") {
    mode = "scene";
    stopCycle();
    await pauseClock();
    await showPenaltyFeedback(res.penalty_ms);
    if (state.status !== "running") return finish();
    await playLines(res.lines);
    if (state.status !== "running") return finish();
    return resumeBeat();
  }
  // A chain's pick was right and the chain goes on: the lines between picks, then the next pick. An evidence
  // option ("card") goes on to a card pick whether it is right or not, which the engine says only once a card is
  // put forward; the evidence screen's splash brings the cards in either way.
  if (res.result === "right" || res.result === "card") {
    const lines = toNextPick(res.lines || []);
    if (lines.length || res.result === "card") {
      mode = "scene";
      await pauseClock();
      await playLines(lines);
      if (state.status !== "running") return finish();
    }
    if (res.result === "card") await showEvidenceSplash();
    return resumeBeat();
  }
  // "done" is a chain's last pick, which solves its debate as a single right answer does, and breaks the
  // statement its word is in.
  if (res.result !== "correct" && res.result !== "done") {
    console.warn("rejected", res);
    return renderBeat();
  }
  mode = "scene";
  clearStage();
  await pauseClock();
  if (res.result === "done") await shatterStatement(beat);
  else {
    playSfx("good");
    await splash(SOLVED_SPLASH[beat.type], "good", 1300);
  }
  const proof = res.proof || { evidence: [] };
  if ((beat.type === "debate" || beat.type === "choice") && proof.evidence.length) {
    // A hypothesis agreed with is borne out by its proof, where a broken word is contradicted by it.
    await sheet(agreeing(beat.chain) ? "찬동의 근거" : "모순의 근거", proof.evidence);
  }
  await playLines(res.lines);
  if (res.revealed && res.revealed.length) await drawEntries(res.revealed, null, [], { markNew: true });
  if (state.status === "running") await enterBeat();
  else finish();
}

// ---- start / end ---------------------------------------------------------------

function overlay(html, button, onClick) {
  const card = $("#overlay .card");
  card.innerHTML = html;
  const btn = document.createElement("button");
  btn.className = "px red";
  btn.textContent = button;
  btn.onclick = onClick;
  if (state.has_library) {
    const actions = document.createElement("div");
    actions.className = "result-actions";
    const chapters = document.createElement("button");
    chapters.className = "px";
    chapters.textContent = "챕터 선택";
    chapters.onclick = () => openLibrary("chapter");
    actions.append(btn, chapters);
    card.append(actions);
  } else card.append(btn);
  $("#overlay").hidden = false;
}

// Title screen: the trial HUD stays hidden until the game starts.
function showStart() {
  mode = "start";
  clearStage();
  closeDossier();
  hideInvestigation();
  showPortrait(null);
  $("#stage").classList.add("titled");
  renderTitle(state, { resume: attachTrial, start: () => beginTrial(), library: (kind) => openLibrary(kind) });
}

// Into the game where the server has it: the investigation, the beat under way, or the end. The title's
// "이어하기" comes here after a reload, as ?attach does; the talk log is the one kept from before (log.js).
// The round under way had its card shown before the reload, so it is not dealt again.
function attachTrial() {
  $("#stage").classList.remove("titled");
  if (state.format === "story") return state.phase === "table" ? openGame(false) : renderStory();
  if (state.status === "investigating") return investigateThenTrial();
  if (state.status !== "running") return finish();
  shownRound = state.beat.phase;
  playScene(trialScene(shownRound));
  renderBeat();
}

async function beginTrial(skipOpening = false, selected = null) {
  mode = "scene";
  $("#stage").classList.remove("titled");
  accept(selected ?? await api("/api/reset", {}));
  startLog();
  clearUnread();
  lastSuspects = null;
  shownMs = Infinity;
  renderedBeat = null;
  shownRound = null;
  if (state.format === "story") setupStory();
  await openGame(skipOpening);
}

async function openGame(skipOpening) {
  mode = "scene";
  if (state.format === "story") {
    logScene("table", "테이블");
    await playStoryOpening();
    return renderStory();
  }
  if (!skipOpening) {
    logScene("table", "테이블");
    await playOpening(state); // the table setting: board, scenario and role cards, the night's timeline, and the talk over them
  }
  if (!skipOpening) await splash("수사 개시");
  await investigateThenTrial();
}

// The clock does not run in the investigation; once the engine starts the trial, the view holds
// the clock for the splash, the opening talk and the first beat's bridge, and renderBeat lets it go.
async function investigateThenTrial() {
  mode = "investigate";
  logScene("investigation", "수사");
  await investigate();
  mode = "scene";
  await pauseClock();
  await splash("재판 개시");
  playScene("trial");
  logScene("trial", "재판");
  await playLines(state.opening);
  await enterBeat();
}

// A game that ends (won, or a slice played to its last beat) closes with its outro; then the role cards
// are turned to their backs and the table talks over them (opening.js revealRoles), and the result, under the
// game's box closed again where the pack has one (gamebox.js).
async function finish() {
  if (mode === "done") return;
  if (state.format === "story") clearStoryRoom();
  mode = "done";
  playScene("default");
  clearStage();
  if (state.format === "story") renderTrack();
  logScene("outro", "맺음");
  if (state.status === "won" && state.outro.length) await playLines(state.outro);
  reachedPick();
  if (state.roles.length) {
    await revealRoles(state);
    reachedPick();
  }
  const [main, ms] = fmt(state.remaining_ms);
  // A slice (a trial cut at a beat, state.until) has only moved the discussion on when it is won.
  overlay(
    state.status === "won"
      ? `<h1>${state.until ? "논의 진전" : "진상 규명"}</h1><p>남은 시간 ${main}${ms}</p>`
      : `<h1>시간 초과</h1>`,
    "다시 하기",
    () => {
      $("#overlay").hidden = true;
      if (state.has_library) beginTrial();
      else showStart();
    },
  );
  await showResultBox(state);
}

wireDossier();
$("#bubble .go").onclick = async () => {
  const action = pending;
  const card = pendingCard;
  closeBubble();
  if (card) {
    playSfx("cardSlam");
    if (!reducedMotion()) {
      card.classList.add("slam");
      await wait(240);
    }
  }
  if (state.format === "story") storyAct(action);
  else submit(action);
};
$("#bubble .back").onclick = closeBubble;
// The whole statement panel advances on tap, not just the glyphs of the text.
$("#panel").onclick = () => { if (mode === "trial") advance(); };

// The tab and the home-screen icon carry the game's title, which comes with the state.
function nameThePage(title) {
  document.title = title;
  document.querySelector('meta[name="apple-mobile-web-app-title"]').content = title;
}

(async () => {
  accept(await api("/api/state"));
  preloadPortraits(state);
  if (state.card_front) await loadCardFront(state);
  resumeLog();
  nameThePage(state.game_title);
  // ?autostart restarts the trial without the title and the opening; ?attach renders the
  // trial exactly where the server is (agentctl drives it, a headless browser screenshots it).
  const params = new URLSearchParams(location.search);
  if (state.format === "story") setupStory();
  if (params.has("attach")) attachTrial();
  else if (params.has("autostart")) beginTrial(state.format !== "story");
  else showStart();
  if (params.has("opening")) { // lay one step of the opening for headless screenshots
    $("#overlay").hidden = true;
    $("#title").hidden = true;
    showOpeningStep(state, Number(params.get("opening")) || 0);
  }
  if (params.get("dossier")) {
    $("#overlay").hidden = true;
    $("#title").hidden = true;
    openDossier(params.get("dossier"));
  }
  requestAnimationFrame(tick);
  setInterval(poll, 1000);
})();
