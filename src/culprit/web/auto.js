// AUTO: the talk moves on by itself. While it is on, a line of the dialogue box (talk.js), once it is typed out
// whole, stays up a short while and then moves on as a tap would; a relay waits so once all of its words are
// said. A tap still moves on at once, and the skip (skip.js) works as ever. While the talk log (log.js) is open
// the line waits under it, and once the log closes the line has its whole while again.
//
// Only the dialogue box's lines wait on it (talk.js tapped), so it never stands in for the player: options,
// rebuttals, quizzes, questions, people, the cards laid on the table and the proof sheet all wait for the
// player as before. The debate's statements already move on by themselves (debate.js readMs).
//
// The button sits in the HUD row beside the skip and shows while it does (skip.js renderSkip); A presses it
// (keys.js). Whether it is on is the viewer's own setting, kept as the others are (hud.js loadSwitch).
const AUTO_KEY = "culprit.auto";

// How long a line stays up once it is typed out, in ms. The typing already paces the reading, so the hold is
// one short flat while: a time per letter on top of it played too slow.
const AUTO_HOLD_MS = 1500;

let autoOn = loadSwitch(AUTO_KEY);
let autoLine = null; // the line up now that AUTO moves on: { ms, done }
let autoTimer = null;

// Starts the line's reading time afresh as things stand: it runs while AUTO is on and the log is closed.
function armAuto() {
  clearTimeout(autoTimer);
  autoTimer = null;
  if (autoLine && autoOn && !logOpen()) autoTimer = setTimeout(autoLine.done, autoLine.ms);
}

// The line now up, whole: AUTO calls `done` once it has stayed up its while. Returns how to stop, for when a
// tap or a skip moves the line on first.
function autoMoveOn(done) {
  const line = { ms: AUTO_HOLD_MS, done };
  autoLine = line;
  armAuto();
  return () => {
    if (autoLine !== line) return;
    autoLine = null;
    armAuto();
  };
}

function renderAuto() {
  $("#auto").setAttribute("aria-pressed", String(autoOn));
}

$("#auto").onclick = () => {
  autoOn = !autoOn;
  storeSwitch(AUTO_KEY, autoOn);
  renderAuto();
  armAuto();
};
renderAuto();
