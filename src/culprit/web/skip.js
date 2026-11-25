// Skipping talk. While the cast talk (the opening at the table, a talk scene, a wrong pick's lines, the
// lines between a chain's picks), and while a broken statement shatters (shatter.js), a ">>" button sits
// in the HUD row beside the settings buttons. It, or S (keys.js), passes over the rest of the talk and
// over whatever else the story would still show before the player next has something to do: further
// talk, the round card, cards dealt after an answer. The screen that next waits for the player calls
// reachedPick(), and from there on everything plays again.
//
// Skipping only stops the waiting. Every request the story makes on the way (the clock held and let go,
// the trial begun) is still made, in its order, so a skipped scene leaves the engine exactly where a
// watched one would; what was said is never sent to the engine, so it cannot weigh on a verdict. The lines
// passed over still go into the talk log (log.js), marked as skipped.
let skipping = false;
let talkDepth = 0; // talks under way, one inside another (the opening's lines are in the opening)
const skipWaiters = new Set();

// AUTO's button (auto.js) stands beside the skip and comes and goes with it: while talk is being skipped
// there is nothing left for either to do.
function renderSkip() {
  const away = talkDepth === 0 || skipping;
  $("#skip").hidden = away;
  $("#auto").hidden = away;
}

// Runs `play` as talk: the skip button shows while it runs.
async function inTalk(play) {
  talkDepth += 1;
  renderSkip();
  try {
    return await play();
  } finally {
    talkDepth -= 1;
    renderSkip();
  }
}

// Waits for what `start` listens for, or for a skip, whichever comes first; at once while skipping.
// `start` gets the callback that ends the wait and returns how to stop listening. True when skipped.
function untilSkipped(start) {
  if (skipping) return Promise.resolve(true);
  return new Promise((resolve) => {
    let over = false;
    let stop = null;
    const end = (skipped) => {
      if (over) return;
      over = true;
      skipWaiters.delete(onSkip);
      if (stop) stop();
      resolve(skipped);
    };
    const onSkip = () => end(true);
    skipWaiters.add(onSkip);
    stop = start(() => end(false));
  });
}

function pauseFor(ms) {
  return untilSkipped((done) => {
    const timer = setTimeout(done, ms);
    return () => clearTimeout(timer);
  });
}

function skipTalk() {
  if (skipping || talkDepth === 0) return;
  skipping = true;
  renderSkip();
  for (const onSkip of [...skipWaiters]) onSkip();
}

function reachedPick() {
  skipping = false;
  renderSkip();
}

$("#skip").onclick = skipTalk;
