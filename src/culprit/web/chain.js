// The rebuttal chain (docs/question-chain-design.md "반박 사슬"): a challenged word is broken by its retort,
// the card an evidence retort goes on to and now and then a quiz, with the cast talking between them
// and the player explaining the steps nobody picks. The engine holds the chain (state.beat.chain)
// and judges every pick; this file draws the pick the engine is on and sends it. The lines between
// picks and a wrong pick's three lines come back with the answer and play like any other lines (app.js
// submit), and the view then draws the pick the state is on, which after a wrong pick is the same again.
//
// Each pick has its screen, and past the retort a dot per pick shows how far the chain has come. Over the
// retort the dots would only count the picks ahead, and that count tells too much: a debate that agreeing
// solves has no picks past it, so where hypotheses mix with retorts, more than one dot would say that
// agreeing is wrong. (The engine counts the debate's picks over every word, so a word that breaks nothing
// has as many past it.)
//   retort  the word's options as speech bubbles in the #rebut column beside the challenged statement,
//           then the way back. They are drawn the same whatever they say (a counter, an evidence
//           option, two to four new possibilities): how an option looks must not tell whether it is right.
//   agree   a hypothesis's word offers agreeing with it (찬동, docs/engine-contract.md): one button in the
//           agree colour, set apart from the retorts' bubbles, where those would stand. The word does not
//           tell which it offers until it is pointed at: every red word is drawn alike (debate.js).
//   dual    a story word offers both agreement and rebuttal, with a badge naming each action.
//   card    the evidence screen's grid in #choices, turned in pages, under the engine's question.
//   quiz    the player's broken-off line held in the dialogue box, and over it the words that would
//           finish it as speech bubbles. Nothing frames a blank: the line itself is the question.
//
// Questions (ask.js) sit by the bubbles: a retort has its word's question beside it, and every later step
// the "질문" button that lists the debate's questions, whose answers are the material of the picks.

function showChain() {
  const chain = state.beat.chain;
  const kinds = new Set(chain.options.map((o) => o.kind));
  if (kinds.size !== 1) throw new Error(`chain step ${chain.step} mixes option kinds: ${[...kinds]}`);
  const [kind] = kinds;
  if (kind === "card") return showCardStep(chain);
  if (kind === "quiz") return showQuiz(chain);
  if (kind !== "text" && kind !== "agree") throw new Error(`chain step ${chain.step} has options of an unknown kind: ${kind}`);
  const { statement, seg } = chainWord(chain);
  // Only the retort can be left: once past it there is no way out of the chain, so leaving and coming back
  // cannot wipe the wrong picks counted against it.
  showChips({ statement, seg, chain, kind: kind === "agree" ? "agree" : "retort", options: chain.options,
    asks: seg.inquiry ? [seg.inquiry] : [],
    onBack: leaveRetort, onPick: (o) => submit({ type: "chain_pick", option: o.id, step: chain.step }) });
}

// A word whose options agree with its hypothesis: solved, it is borne out instead of broken (shatter.js, app.js).
function agreeing(chain) {
  return !!chain && chain.options.length > 0 && chain.options.every((o) => o.kind === "agree");
}

// The challenged statement and its word.
function chainWord(chain) {
  const statement = state.beat.statements.find((s) => s.id === chain.keyword.statement);
  const seg = statement && statement.segments.find((g) => g.fact === chain.keyword.fact);
  if (!seg) throw new Error(`the chain's word ${chain.keyword.statement}/${chain.keyword.fact} is not in the debate`);
  return { statement, seg };
}

// The engine lets the word go, so pointing at a word, or asking a question, starts afresh.
async function closeRetort() {
  const res = await api("/api/act", { type: "chain_close", beat: state.beat.id });
  accept(res.state);
  if (res.result !== "closed") console.warn("the retort was not left", res);
}

// Back from a word's retorts to the debate, which goes on as it was.
async function leaveRetort({ close = closeRetort, resume = backToDebate } = {}) {
  await close?.();
  return resume();
}

// A dot per pick: the ones made lit, the one being made ringed. Hidden without a chain, and over the retort.
function drawSteps(el, chain) {
  el.hidden = !chain || chain.step === 0;
  if (el.hidden) return el.replaceChildren();
  el.setAttribute("aria-label", `${chain.step + 1}/${chain.steps}`);
  el.innerHTML = Array.from({ length: chain.steps }, (_, i) =>
    `<i class="${i < chain.step ? "done" : i === chain.step ? "on" : ""}"></i>`).join("");
}

// The chips of a word in the #rebut column, the challenged statement held in its panel (and, held upright,
// where the column covers the panel, quoted over the chips).
//   kind     "retort" or "dual" for a word's options, "ask" for a list of questions (ask.js)
//   asks     question ids for buttons in the column's foot; null puts the "질문" button there instead
//            when the debate has questions
//   onBack   the way back, shown as "돌아가기" when given
let rebutSpeaker = null;

function showChips({ statement, seg, hold = holdStatement, chain = null, kind, options, asks = [], onBack = null, onPick }) {
  stopCycle();
  $("#choices").hidden = true;
  releaseLine();
  hold(statement, seg);
  rebutSpeaker = statement.speaker;
  const box = $("#rebut");
  const who = box.querySelector(".said .who");
  who.textContent = person(statement.speaker).name;
  who.style.setProperty("--c", personColor(statement.speaker));
  box.querySelector(".said p").replaceChildren(...statement.segments.flatMap((part) => {
    if (part !== seg) return richNodes(part.text);
    const word = document.createElement("span");
    word.className = part.fact ? "kw" : "qw";
    word.replaceChildren(...richNodes(part.text));
    return [word];
  }));
  drawColumn({ chain, kind, options, asks, onBack, onPick });
}

// A quiz: the player's broken-off line held in the dialogue box, the words that finish it standing on the
// box. The line is the one said last before the pick (`prompt`); back at the same quiz after a wrong pick it is
// said again, so the once key counts the wrong picks.
function showQuiz(chain) {
  hideRebuttals();
  $("#choices").hidden = true;
  $("#panel").hidden = true;
  rebutSpeaker = null;
  holdLine({ speaker: playerId(), text: chain.prompt }, `${state.beat.id}/quiz/${chain.step}/${chain.wrong_in_chain}`);
  drawColumn({ chain, kind: "quiz", options: chain.options, asks: null,
    onPick: (o) => submit({ type: "chain_pick", option: o.id, step: chain.step }) });
  placeQuiz();
}

// The column stands on the dialogue box, however tall the box is drawn: its foot is the box's top.
function placeQuiz() {
  const box = $("#rebut");
  if (box.hidden || box.dataset.kind !== "quiz") return;
  const talk = $("#dialogue").getBoundingClientRect();
  box.style.setProperty("--talk-top", `${$("#stage").getBoundingClientRect().bottom - talk.top}px`);
}
addEventListener("resize", placeQuiz);

// The column: the dots, the chips, the questions and the way back. A pick hides the column; the line held
// under a quiz stays until whatever the pick plays takes the dialogue box.
function drawColumn({ chain, kind, options, asks, onBack = null, onPick }) {
  const box = $("#rebut");
  box.dataset.kind = kind;
  drawSteps(box.querySelector(".steps"), chain);
  box.querySelector(".list").replaceChildren(...options.map((o, i) => {
    if (kind === "ask") return questionButton(o.id, { listed: true, i });
    const btn = document.createElement("button");
    btn.style.setProperty("--i", i);
    if (kind === "dual") {
      const agree = o.mode === "agree";
      btn.className = `px opt ${agree ? "agree" : "paper bub refute"}`;
      btn.innerHTML = `<span class="action-badge">${agree ? "동의" : "반론"}</span> <span>${esc(o.label)}</span>`;
    } else {
      btn.className = `px opt ${kind === "agree" ? "agree" : "paper bub"}`;
      // In the original chain the agreement button says "찬동". Its full reply plays after the pick.
      btn.innerHTML = kind === "agree" ? `${sprite("agree")}<span>찬동</span>` : esc(o.label);
    }
    btn.onclick = () => {
      hideRebuttals({ keepLine: true });
      return onPick(o);
    };
    return btn;
  }));
  const foot = box.querySelector(".foot .asks");
  foot.replaceChildren(...(asks ? asks.map((id) => questionButton(id, { i: options.length })) : questionsOpener(options.length)));
  const back = box.querySelector(".back");
  back.hidden = !onBack;
  back.onclick = onBack && (() => { hideRebuttals(); return onBack(); });
  back.style.setProperty("--i", options.length + 1);
  box.hidden = false;
  // The column stands on the screen's foot, so a short page leaves no gap above the page turner.
  pageList(box.querySelector(".list"), { room: box, hold: false });
}

function hideRebuttals({ keepLine = false } = {}) {
  $("#rebut").hidden = true;
  if (!keepLine) releaseLine();
  document.querySelectorAll("#statement .picked").forEach((word) => word.classList.remove("picked"));
  if (rebutSpeaker) showPortrait(rebutSpeaker);
  rebutSpeaker = null;
}

// A card step is the evidence screen: the entries the engine offers, each named as the engine names
// it, put forward through the confirm bubble, under the engine's question. A piece that is not an entry
// of the notebook (an answer found earlier) comes with no `evidence` and is drawn by its label alone.
function showCardStep(chain) {
  hideRebuttals();
  $("#panel").hidden = true;
  showPortrait(null);
  const choices = chain.options.map((o) => {
    if (!o.evidence) return { key: o.id, title: o.label, entry: null };
    const e = state.evidence.find((entry) => entry.id === o.evidence);
    if (!e) throw new Error(`chain option ${o.id} puts forward ${o.evidence}, which is not in the entry book`);
    return { key: o.id, title: o.label, entry: e };
  });
  renderChoices(choices, (c, btn) => confirmAction("제시", c.title, { type: "chain_pick", option: c.key, step: chain.step }, btn, c.entry),
    { chain, cards: true });
}
