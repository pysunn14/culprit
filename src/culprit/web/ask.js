// Questions in a debate (docs/question-chain-design.md "토론의 질문"). A word of a statement may carry a
// question ("오르골이란?"): a word with only a question is drawn apart from the pink words (debate.js)
// and opens its question alone; a pink word with one has it beside its retorts (chain.js). Past the
// retort every question of the debate stays within reach through the "질문" button by the chain's dots.
// A question may open a statement of the debate (논의 발전, `develop`): it is not on the table until
// the answer is heard, and the debate then goes on from it (developDebate).
//
// Asking costs nothing and locks nothing, so the clock and the penalty marks stay as they are. The one
// who knows answers in the dialogue box; what the answer teaches joins the card it is about as a line
// of its own (state.evidence[].notes), and the card comes out of the notebook with the line written on
// it. A question asked before is marked; asking it again plays the same answer (`again`) and adds no line.

function inquiryOf(id) {
  const inquiry = state.beat.inquiries.find((q) => q.id === id);
  if (!inquiry) throw new Error(`question ${id} is not one of this debate's`);
  return inquiry;
}

function wasAsked(id) {
  return state.asked.includes(id);
}

// A question's button: its label after a question mark, marked once asked. `listed` buttons are the
// options of a list of questions (numbered for the keys); the others sit in the foot by the options.
function questionButton(id, { listed = false, i = 0 } = {}) {
  const inquiry = inquiryOf(id);
  const btn = document.createElement("button");
  btn.className = `px ask${listed ? " opt" : ""}${wasAsked(id) ? " asked" : ""}`;
  btn.style.setProperty("--i", i);
  btn.innerHTML = `${sprite(wasAsked(id) ? "asked" : "ask")}<span>${esc(inquiry.label)}</span>`;
  btn.onclick = () => askQuestion(id);
  return btn;
}

// The "질문" button past a chain's retort, when the debate has questions at all.
function questionsOpener(i) {
  if (!state.beat.inquiries.length) return [];
  const btn = document.createElement("button");
  btn.className = "px ask open";
  btn.style.setProperty("--i", i);
  btn.innerHTML = `${sprite("ask")}<span>질문</span>`;
  btn.onclick = showQuestionList;
  return [btn];
}

// A word with only a question: the statement held with the word lit, its question and the way back.
function openWordQuestion(statement, seg) {
  stopCycle();
  showChips({ statement, seg, kind: "ask", options: [], asks: [seg.inquiry], onBack: backToDebate, onPick: null });
}

// Every question of the debate, from a chain's step; back returns to the step.
function showQuestionList() {
  const chain = state.beat.chain;
  const statement = state.beat.statements.find((s) => s.id === chain.keyword.statement);
  const seg = statement.segments.find((g) => g.fact === chain.keyword.fact);
  showChips({ statement, seg, chain, kind: "ask", options: state.beat.inquiries, asks: [], onBack: showChain, onPick: null });
}

// Ask, hear the answer, see the line it adds to its card, and go back to where the question was asked:
// the debate, the retorts or the chain's step, which the state says (app.js resumeBeat).
async function askQuestion(id) {
  const label = inquiryOf(id).label;
  stopCycle();
  hideRebuttals();
  $("#choices").hidden = true;
  const res = await api("/api/act", { type: "ask", beat: state.beat.id, inquiry: id });
  accept(res.state);
  if (res.result !== "answered") {
    console.warn("question rejected", res);
    return state.status === "running" ? resumeBeat() : finish();
  }
  const opened = res.develop.map((d) => d.statement);
  // Asked at a word's retorts, a question that opens statements lets the word go, as its way back does, so the
  // debate comes back at the new statement. It is let go now, while the clock runs: the engine takes no move
  // while the clock is held for the answer.
  if (opened.length && state.beat.chain && state.beat.chain.step === 0) await closeRetort();
  mode = "scene";
  await pauseClock();
  logAsk(label);
  await playLines(res.lines);
  if (res.note && !res.again) await writeOnCard(res.note);
  if (state.status !== "running") return finish();
  if (opened.length) await developDebate(opened);
  return resumeBeat();
}

// A question that opens statements moves the debate on (논의 발전): the splash, then the new statements squeeze
// into the row of statements and the debate goes on from the first of them. Past a word's retort there is no way
// out of the chain, and the new statements wait in the row for the debate to come back.
async function developDebate(opened) {
  await splash("논의 발전");
  squeezeIn(opened);
  if (!state.beat.chain) goOnFrom(opened[0]);
}

// The card a question's answer adds to comes out of the notebook face up, the new line writing itself in
// under what the card said before, and goes back in after a tap (opening.js dealOverTable).
async function writeOnCard(note) {
  const e = state.evidence.find((entry) => entry.id === note.evidence);
  if (!e) throw new Error(`the answer adds a line to ${note.evidence}, which is not in the entry book`);
  if (skipping) return pulseEmblem([note.evidence]);
  pulseEmblem([]);
  const r = $("#emblem").getBoundingClientRect();
  await dealOverTable([[entryCard(state, e, note.text), cardBack("ev", state)]],
    { x: r.left + r.width / 2, y: r.top + r.height / 2, up: true }, (box) => flyIntoNotebook(box, [note.evidence]));
}
