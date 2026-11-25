import shutil
import subprocess

import pytest

from culprit.server import WEB_DIR


def run_web(script, *args):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-", *args], cwd=WEB_DIR, check=True, text=True, input=script)


def test_title_hero_uses_whole_device_pixels_and_matches_the_key_art_when_it_fits():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const window = { devicePixelRatio: 1 };
const picture = { naturalWidth: 288, naturalHeight: 180 };
let art = {
  hidden: false, style: {},
  querySelector: () => picture,
  querySelectorAll: () => [],
};
let hero;
const logo = { offsetHeight: 0, classList: { toggle() {} }, replaceChildren(image) { this.image = image; } };
const menu = { offsetHeight: 0, before(image) { hero = image; } };
const box = {
  clientWidth: 1920, clientHeight: 1080,
  querySelector: (selector) => ({
    ".keyart": art, ".hero-art": hero, ".logo": logo, ".menu": menu,
  })[selector],
};
const context = vm.createContext({
  document: { getElementById: () => box },
  window,
  getComputedStyle: () => ({ paddingTop: "64px", paddingBottom: "68px" }),
  ResizeObserver: class { observe() {} },
  Image: class {
    style = {};
    addEventListener(event, callback) {
      assert.equal(event, "load");
      this.load = callback;
    }
  },
});
vm.runInContext(fs.readFileSync("title.js", "utf8"), context);
context.drawTitleLayers(box, "Title", { logo: "/logo.png", hero: "/hero.png" });
context.fitKeyArt();
assert.deepEqual(hero.style, {});
const s = 7;
assert.equal(art.style.cssText.split(";")[0], `--px:${s}px`);

function assertHeroScale(expected) {
  const dpr = window.devicePixelRatio;
  assert.equal(hero.style.width, (hero.naturalWidth * expected) / dpr + "px");
  assert.equal(hero.style.height, (hero.naturalHeight * expected) / dpr + "px");
  const width = parseFloat(hero.style.width) * dpr;
  const height = parseFloat(hero.style.height) * dpr;
  assert.ok(Number.isInteger(width / hero.naturalWidth));
  assert.ok(Number.isInteger(height / hero.naturalHeight));
  assert.ok(width <= Math.floor(box.clientWidth * dpr * 0.9));
}

Object.assign(hero, { naturalWidth: 60, naturalHeight: 62 });
hero.load();
assertHeroScale(s);

Object.assign(hero, { naturalWidth: 139, naturalHeight: 144 });
context.fitKeyArt();
assertHeroScale(4);

menu.offsetHeight = 266;
logo.offsetHeight = 240;
logo.image.load();
assertHeroScale(2); // Padding, the logo, the menu and the gap leave 430px.

art.hidden = true;
window.devicePixelRatio = 1.25;
Object.assign(box, { clientWidth: 1000, clientHeight: 1040 });
logo.offsetHeight = menu.offsetHeight = 0;
context.fitKeyArt();
assertHeroScale(5);

art = null;
box.clientWidth = 220;
context.fitKeyArt();
assertHeroScale(1);
""")


def test_story_intertitle_waits_for_the_timer_or_the_skip_button():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const listeners = new Map();
const style = new Map();
const flash = {
  hidden: true, replaceChildren() {},
  style: { setProperty: (name, value) => style.set(name, value) },
  addEventListener: (event, fn) => listeners.set(event, fn),
  removeEventListener: (event) => listeners.delete(event),
};
const skip = {};
const auto = {};
let timer, duration;
let cleared = 0;
const context = vm.createContext({
  addEventListener() {},
  reducedMotion: () => false,
  MutationObserver: class { observe() {} disconnect() {} },
  $: (selector) => ({ "#flash": flash, "#skip": skip, "#auto": auto })[selector],
  document: { createElement: () => ({ append() {} }) },
  setTimeout(fn, ms) { timer = fn; duration = ms; return 1; },
  clearTimeout(id) { assert.equal(id, 1); cleared++; },
});
for (const name of ["skip.js", "story.js"]) vm.runInContext(fs.readFileSync(name, "utf8"), context);
const show = () => vm.runInContext('inTalk(() => showStoryIntertitle({ title: "Hall", time_label: "Midnight", place: "Hall" }))', context);
(async () => {
  const first = show();
  assert.equal(flash.hidden, false);
  assert.equal(skip.hidden, false);
  listeners.get("click")?.();
  await Promise.resolve();
  assert.equal(flash.hidden, false);
  assert.equal(listeners.has("click"), false);
  assert.equal(duration, 2400);
  assert.equal(style.get("--intertitle-duration"), duration + "ms");
  assert.ok(fs.readFileSync("style.css", "utf8").includes("animation: band var(--intertitle-duration)"));
  timer();
  await first;
  assert.equal(flash.hidden, true);
  assert.equal(skip.hidden, true);
  const second = show();
  skip.onclick();
  await second;
  assert.equal(flash.hidden, true);
  assert.equal(cleared, 2);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


@pytest.mark.parametrize("verdict", ["backed", "lack", "wrong_card"])
def test_story_free_wrong_pick_plays_sound_and_reply_without_penalty_feedback(verdict):
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const verdict = process.argv[2];
const trace = [];
const reply = {
  phase: "debate", step: "responding", version: 2, selected_word: null, line_run: [{ text: "reply" }],
};
const context = vm.createContext({
  verdict, trace, assert,
  state: { version: 1 }, mode: "trial",
  $: () => ({ style: { setProperty() {} }, classList: { contains: () => false, remove() {}, toggle() {} } }),
  addEventListener() {}, stopCycle() {}, logScene() {}, console,
  clearTimeout() {}, cutSwap: null, clearStage() {}, renderTrack() {}, playScene() {}, resolveMusicScene: (scene) => scene,
  BEAT_KIND: { debate: "debate" },
  pauseClock: async () => trace.push("pause"), playSfx: (sound) => trace.push(sound),
  showPenaltyFeedback: () => assert.fail("displayed a penalty"),
  playLines: async (lines) => trace.push(...lines.map(({ text }) => text)),
  accept(next) { context.state = next; },
  async api(_path, action) {
    if (action.type === "pick") return { result: verdict, penalty_ms: 0, state: reply };
    assert.equal(action.type, "advance_lines");
    assert.equal(action.count, 1);
    return { result: "advanced", state: { ...reply, step: "choosing", version: 3 } };
  },
  resumeClock: async () => trace.push("resume"), reachedPick() {},
});
vm.runInContext(fs.readFileSync("story.js", "utf8"), context);
vm.runInContext(`
  chooseStory = () => {};
  storyAct({ type: "pick", version: 1, word: "word", card: verdict === "wrong_card" ? "card" : null });
`, context).then(() => {
  assert.deepEqual(trace, ["pause", "bad", "reply", "resume"]);
}).catch((error) => { console.error(error); process.exitCode = 1; });
""", verdict)


def test_story_cuts_music_before_impacts_and_plays_the_snapshot_scene():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const trace = [];
const full = Object.fromEntries(["default", "trial", "climax", "deduction", "suspense"]
  .map((scene) => [scene, `/music/${scene}`]));
const base = { default: full.default, trial: full.trial };
const choosing = {
  version: 1, phase: "debate", step: "choosing", debate_index: 1,
  choices: [{ word: "word", text: "the word", speaker: "p1" }],
};
const element = { children: [], classList: { toggle() {} }, setAttribute() {} };
let response;
let expiresOnPause = false;
const context = vm.createContext({
  assert, trace, console, mode: "trial", cutSwap: null, BEAT_KIND: { debate: "debate" },
  Audio: class {
    src = "";
    paused = true;
    currentTime = 0;
    play() {
      this.paused = false;
      trace.push(["play", this.src, this.currentTime]);
      return Promise.resolve();
    }
    pause() { this.paused = true; trace.push("pause"); }
  },
  document: { querySelector: () => element, getElementById: () => element, addEventListener() {} },
  loadValue: () => null, loadSwitch: () => false,
  clearTimeout() {}, stopCycle() {}, renderTrack() {}, logScene() {},
  clearStage() { context.stageClearedAt = trace.length; },
  reachedPick() {},
  async resumeClock() { if (context.state.followup) trace.push("clock:resume"); },
  async pauseClock() {
    if (!context.state.followup) return;
    trace.push("clock:pause");
    if (expiresOnPause) context.state = { ...context.state, finished: true };
  },
  async api() { return response; },
  accept(next) { context.state = next; },
});
const run = (source) => vm.runInContext(source, context);
for (const name of ["music.js", "story.js"]) run(fs.readFileSync(name, "utf8"));
run(`
  clearStoryRoom = () => {};
  chooseStory = () => { if (state.followup) trace.push("followup"); };
  playStoryRun = async () => { trace.push("reply"); return { version: -1 }; };
  playStoryScene = async () => ({ version: -1 });
  async function showEvidenceSplash() {
    await Promise.resolve();
    trace.push(music.paused ? "splash" : "loud splash");
  }
  async function shatterKeyword(debate, statement, fact, agree) {
    assert.equal(stageClearedAt, 1);
    assert.equal(debate, "story:1");
    assert.equal(statement.id, "word");
    assert.equal(fact, "word");
    await Promise.resolve();
    assert.equal(music.paused, true);
    trace.push(agree ? "agree" : "shatter");
  }
  function finish() { playScene("default"); }
`);

async function transition({ tracks = full, from, to, action, result, effect, finished = false, followup = false }) {
  context.state = { ...choosing, music: tracks, music_scene: from };
  await run("renderStory()");
  run("music.currentTime = 7");
  trace.length = 0;
  response = { result, penalty_ms: 0, state: {
    ...context.state, version: 2, step: finished ? "finished" : followup ? "choosing" : "responding",
    phase: finished ? "finished" : "debate", music_scene: to, finished, followup,
  } };
  await run(`storyAct(${JSON.stringify({ version: 1, ...action })})`);
  assert.deepEqual(trace, ["pause", ...(followup ? ["clock:pause"] : []), ...(effect ? [effect] : []),
    ["play", tracks[expiresOnPause ? "default" : to] || tracks.trial, 0],
    ...(finished || expiresOnPause ? [] : followup ? ["clock:resume", "followup"] : ["reply"])]);
}

(async () => {
  const pick = { type: "pick", word: "word", card: "card" };
  const followup = { type: "followup", option: 0 };
  await transition({ from: "trial", to: "suspense", action: pick, result: "combo_shift", effect: "splash" });
  for (const tracks of [full, base]) {
    await transition({ tracks, from: "suspense", to: "deduction", action: pick, result: "correct", effect: "shatter" });
  }
  const zeroRefute = { ...pick, card: null, mode: "refute" };
  const zeroAgree = { ...pick, card: null, mode: "agree" };
  await transition({ from: "trial", to: "suspense", action: zeroRefute,
    result: "zero_break", effect: "shatter", followup: true });
  await transition({ from: "trial", to: "suspense", action: zeroAgree,
    result: "zero_agree", effect: "agree", followup: true });
  expiresOnPause = true;
  await transition({ from: "trial", to: "suspense", action: zeroAgree, result: "zero_agree", followup: true });
  expiresOnPause = false;
  await transition({ from: "suspense", to: "deduction", action: { ...pick, mode: "agree" },
    result: "agree_correct", effect: "agree" });
  await transition({ from: "suspense", to: "deduction", action: followup, result: "correct" });
  await transition({ from: "suspense", to: "default", action: followup, result: "correct", finished: true });

  context.state = { ...choosing, music: base };
  await run("renderStory()");
  assert.equal(run("music.src"), base.trial);
  run("music.currentTime = 7");
  trace.length = 0;
  for (const scene of ["climax", "deduction", "suspense"]) {
    context.state.music_scene = scene;
    await run("renderStory()");
  }
  assert.deepEqual(trace, []);
  assert.equal(run("music.currentTime"), 7);

  run('music.pause(); storyDiscoveryPhase = "scene"');
  context.state = { ...context.state, phase: "scene", music_scene: "default" };
  trace.length = 0;
  await run("renderStory()");
  assert.deepEqual(trace, []);
  context.state = { ...choosing, music: full, music_scene: "climax" };
  await run("renderStory()");
  assert.deepEqual(trace, [["play", full.climax, 0]]);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_story_mixed_chips_offer_both_modes_and_agree_can_open_the_card_hand():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const actions = [];
const trace = [];
const parts = {};
const $ = (selector) => parts[selector] ??= {
  hidden: true, dataset: {}, style: { setProperty() {} },
  querySelector: (child) => $(`${selector} ${child}`),
  replaceChildren(...children) { this.children = children; },
};
const choices = [
  { word: "유리", text: "유리가 깨졌어.", agree: "유리 조각을 <봤어>..", counter: "유리가 아니야." },
  { word: "열쇠", text: "열쇠가 있었어.", agree: "열쇠가 필요했어.", counter: "열쇠가 없었어." },
  { word: "기록", text: "기록이 남았어.", agree: null, counter: "기록이 없어." },
];
const evidence = [{ name: "열쇠 사진" }];
const state = {
  version: 1, debate_index: 1, debate_speaker: "참석자", step: "choosing",
  selected_word: null, choices, evidence,
};
let pressWord, selectStatement, cardHand;
const context = vm.createContext({
  $, console, state, mode: "trial",
  document: { createElement: () => ({ style: { setProperty() {} }, replaceChildren() {} }), querySelectorAll: () => [] },
  addEventListener() {}, stopCycle() {}, releaseLine() {}, showPortrait() {}, holdRenderedStatement() {}, logLine() {},
  person: () => ({ name: "참석자" }), personColor: () => "white", richNodes: (t) => [t],
  esc: (t) => t.replaceAll("<", "&lt;").replaceAll(">", "&gt;"),
  plainText: (t) => t, readMs: () => 5000, schedule() {}, pageList() {},
  drawStatement(statement, tap) { pressWord = () => tap(statement.segments[1]); },
  renderPager(_statements, { select }) { selectStatement = select; },
  renderChoices(cards, pick, options) { trace.push("hand"); cardHand = { cards, pick, options }; },
  confirmAction: (_tag, _title, action) => action,
  pauseClock: async () => trace.push("pause"), playSfx: (sound) => trace.push(sound),
  showEvidenceSplash: async () => trace.push("splash"),
  accept(next) { context.state = next; },
  async api(path, action) {
    assert.equal(path, "/api/act");
    actions.push(JSON.parse(JSON.stringify(action)));
    const agrees = action.word === "열쇠" && action.mode === "agree";
    return { result: agrees ? "agree" : "backed", penalty_ms: 0, state: {
      ...context.state, version: action.version + 1,
      selected_word: agrees ? action.word : null, selected_mode: agrees ? action.mode : null,
    } };
  },
});
const run = (source) => vm.runInContext(source, context);
for (const script of ["chain.js", "story.js"]) run(fs.readFileSync(script, "utf8"));
run("renderStory = () => chooseStory(state.version); chooseStory(1)");
const box = $("#rebut");
const chips = () => $("#rebut .list").children;

(async () => {
  pressWord();
  assert.equal(box.dataset.kind, "dual");
  assert.equal(box.hidden, false);
  assert.equal(chips().length, 2);
  assert.equal(chips()[0].className, "px opt agree");
  assert.match(chips()[0].innerHTML, /class="action-badge">동의<.*유리 조각을 &lt;봤어&gt;<\/span>/);
  assert.equal(chips()[1].className, "px opt paper bub refute");
  assert.match(chips()[1].innerHTML, /class="action-badge">반론<.*유리가 아니야<\/span>/);
  assert.equal($("#rebut .back").hidden, false);
  await $("#rebut .back").onclick();
  assert.equal(box.hidden, true);
  assert.deepEqual(actions, []);

  pressWord();
  await chips()[0].onclick();
  assert.equal(box.hidden, true);
  pressWord();
  await chips()[1].onclick();
  assert.deepEqual(trace, ["pause", "bad", "pause", "bad"]);

  selectStatement(2);
  pressWord();
  assert.equal(box.dataset.kind, "retort");
  assert.equal(chips().length, 1);
  assert.equal(chips()[0].className, "px opt paper bub");
  assert.equal(chips()[0].innerHTML, "기록이 없어");
  await chips()[0].onclick();

  selectStatement(1);
  pressWord();
  trace.length = 0;
  await chips()[0].onclick();
  assert.deepEqual(actions, [
    { type: "pick", version: 1, word: "유리", card: null, mode: "agree" },
    { type: "pick", version: 2, word: "유리", card: null, mode: "refute" },
    { type: "pick", version: 3, word: "기록", card: null },
    { type: "pick", version: 4, word: "열쇠", card: null, mode: "agree" },
  ]);
  assert.deepEqual(trace, ["pause", "splash", "hand"]);
  assert.equal(cardHand.options.cards, true);
  assert.equal(cardHand.cards[0].entry, evidence[0]);
  assert.deepEqual(JSON.parse(JSON.stringify(cardHand.pick(cardHand.cards[0]))), {
    type: "pick", version: 5, word: "열쇠", card: "열쇠 사진", mode: "agree",
  });
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_chain_column_keeps_legacy_agree_quiz_and_ask_chips():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const parts = {};
const $ = (selector) => parts[selector] ??= {
  hidden: true, dataset: {}, style: { setProperty() {} },
  querySelector: (child) => $(`${selector} ${child}`),
  replaceChildren(...children) { this.children = children; },
};
const context = vm.createContext({
  $, addEventListener() {}, pageList() {},
  document: { createElement: () => ({ style: { setProperty() {} } }) },
  esc: (t) => t, sprite: (name) => `<i>${name}</i>`,
  questionButton: (id, { listed }) => ({ id, listed }),
});
const run = (source) => vm.runInContext(source, context);
run(fs.readFileSync("chain.js", "utf8"));
const first = () => $("#rebut .list").children[0];
const draw = (kind) => run(`drawColumn({ kind: "${kind}", options: [{ id: "item", label: "선택지" }], asks: [] })`);
draw("agree");
assert.equal(first().className, "px opt agree");
assert.equal(first().innerHTML, "<i>agree</i><span>찬동</span>");
draw("quiz");
assert.equal(first().className, "px opt paper bub");
assert.equal(first().innerHTML, "선택지");
draw("ask");
assert.deepEqual(first(), { id: "item", listed: true });
""")


def test_scenario_and_story_hand_reuse_the_shared_card_art_and_inspection():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const parts = {};
const $ = (selector) => parts[selector] ??= { replaceChildren() {}, classList: { add() {}, remove() {} } };
const pin = { room: "hall", people: ["p2"] };
const evidence = [
  { id: "e1", kind: "item", name: "Key", image: "/items/key", description: "A key", map_pin: pin },
  { id: "e2", kind: "place", name: "Room", subject: "hall", description: "A room", map_pin: pin },
  { id: "e3", kind: "person", name: "Guest", subject: "p2", description: "A guest" },
  { id: "e4", kind: "record", name: "Statement", speaker: "n1", description: "A statement", map_pin: pin },
  { id: "e5", kind: "place", name: "Unknown room", description: "An unspecified room" },
  { id: "e6", kind: "person", name: "Unknown guest", description: "An unspecified person" },
];
const state = {
  title: "Title", timeline: [], scene: { place_id: "hall" }, selected_word: "wrong", evidence,
  cast: { p2: { name: "Guest" } }, speakers: { Witness: { id: "n1", name: "Witness" } },
  board: { rooms: [{ id: "hall", name: "Hall" }] },
};
const context = vm.createContext({
  $, state, assert, addEventListener() {}, showPortrait() {}, esc: (text) => text,
  ResizeObserver: class { observe() {} },
  sprite: (name) => `<i>${name}</i>`,
  pixImg: (url, size) => `<img data-src="${url}" data-n="${size}">`,
  dotSprite: (part) => `<i>${part}</i>`,
  boardSlice: (_board, id, w, h) => `${id}:${w}x${h}`,
  evidenceMap: () => '<figure class="evidence-map"></figure>',
  renderChoices(cards, onPick, options) {
    assert.equal(options.cards, true);
    assert.equal(cards.length, evidence.length);
    cards.forEach((card, index) => {
      assert.equal(card.entry, evidence[index]);
      const button = { classList: { contains: () => true, add() {}, remove() {} } };
      onPick(card, button);
      const body = $("#bubble .body").innerHTML;
      assert.ok(body.includes(card.entry.description));
      const pending = vm.runInContext("pending", context);
      assert.equal(pending.card, card.entry.name);
      assert.equal(pending.word, "wrong");
    });
  },
});
for (const name of ["cards.js", "dossier.js", "story.js"]) {
  vm.runInContext(fs.readFileSync(name, "utf8"), context);
}
const hud = fs.readFileSync("hud.js", "utf8");
vm.runInContext(hud.slice(hud.indexOf("function person("), hud.indexOf("function preloadPortraits(")), context);
const app = fs.readFileSync("app.js", "utf8");
vm.runInContext("let pending, pendingCard;" +
  app.slice(app.indexOf("function handCard("), app.indexOf("function fitCardHand(")) +
  app.slice(app.indexOf("function confirmAction("), app.indexOf("function closeBubble(")), context);
vm.runInContext(`
  assert.ok(scenarioCard(state).includes('<div class="art"><i>hall:24x17</i>'));
  assert.ok(scenarioCard({ ...state, scenario_art: "/scenarios/emblem" })
    .includes('<div class="art"><img data-src="/scenarios/emblem" data-n="32">'));
  const cards = state.evidence.map((entry) => handCard(state, { title: entry.name, entry }));
  for (const [index, part, label] of [
    [0, 'data-src="/items/key"', "물건"], [1, "hall:36x26", "현장"],
    [2, ">G</span>", "인물"], [3, ">W</span><i>record-bubble</i>", "기록"],
    [4, "<i>door</i>", "현장"], [5, "ghost", "인물"],
  ]) {
    assert.ok(cards[index].includes(part), cards[index]);
    assert.ok(cards[index].includes(label), cards[index]);
  }
  chooseStory(1);
  for (const index of [0, 1, 3]) {
    const entry = state.evidence[index];
    const expected = index === 0 ? 'data-src="/items/key"' : 'class="evidence-map"';
    assert.ok(dossierEntryCard(entry).includes(expected));
    showStoryCue(state, entry.id);
    assert.ok($("#line-cue").innerHTML.includes(expected));
  }
`, context);
""")


def test_story_discovery_interrupts_typing_and_cleans_up_on_skip_or_reduced_motion():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const trace = [];
const parts = {};
const $ = (selector) => parts[selector] ??= {
  hidden: true, classList: { add() {}, remove() {}, toggle() {} }, replaceChildren() {},
};
const classes = new Map();
for (const selector of ["#stage", "#scene-bg"]) {
  const set = new Set();
  $(selector).classList = { add: (name) => set.add(name), remove: (name) => set.delete(name) };
  classes.set(selector, set);
}
let reduce = false;
let onMotionChange;
let timer;
const context = vm.createContext({
  $, state: { phase: "scene" }, reducedMotion: () => reduce,
  document: { documentElement: {}, createElement: () => ({}) },
  MutationObserver: class { constructor(fn) { onMotionChange = fn; } observe() {} disconnect() {} },
  music: { pause: () => trace.push("pause") }, playSfx: (kind) => trace.push(kind),
  setTimeout(fn, ms) { assert.equal(ms, 1800); timer = fn; },
  clearTimeout() { timer = null; },
  setInterval() { trace.push("typing"); },
  clearInterval() {}, showPortrait() {}, sayAid() {}, logLine() {},
  logSkipped: () => trace.push("skipped"),
});
const run = (source) => vm.runInContext(source, context);
for (const name of ["skip.js", "talk.js", "story.js"]) run(fs.readFileSync(name, "utf8"));
run('tapped = async () => {};');
const show = () => run(`inTalk(() => showLine(
  { speaker: "narrator", text: "발견", effect: "discovery" }, storyLinePresenter(state)))`);
const clean = () => {
  assert.equal($("#flash").hidden, true);
  assert.ok(!classes.get("#stage").has("shock-shake"));
};
let finished = false;
process.on("beforeExit", () => assert.ok(finished, "discovery did not finish"));
(async () => {
  const first = show();
  assert.deepEqual(trace, ["pause", "discovery"]);
  assert.equal($("#flash").className, "discovery");
  assert.equal($("#flash").hidden, false);
  assert.equal($("#dialogue").hidden, true);
  assert.ok(classes.get("#stage").has("shock-shake"));
  assert.ok(classes.get("#scene-bg").has("discovery-tint"));
  timer();
  await first;
  clean();
  assert.deepEqual(trace, ["pause", "discovery", "typing"]);
  await run('enterStoryRoom({}, null, $("#stage"))');
  assert.ok(!classes.get("#scene-bg").has("discovery-tint"));

  const changing = show();
  reduce = true;
  onMotionChange();
  await changing;
  clean();
  assert.equal(timer, null);

  trace.length = 0;
  await show();
  assert.deepEqual(trace, ["pause", "typing"]);
  clean();

  trace.length = 0;
  reduce = false;
  const skipped = show();
  $("#skip").onclick();
  await skipped;
  assert.deepEqual(trace, ["pause", "discovery", "skipped"]);
  clean();
  assert.equal(timer, null);
  finished = true;
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_notebook_switches_between_story_chronicle_and_timetable():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const list = {};
const pane = { querySelector: () => null };
const tab = { dataset: { tab: "times" }, classList: { toggle() {} } };
const state = { format: "story", whereabouts: { slots: [] }, chronicle: [] };
let paged = 0;
let shownTimes = 0;
const context = vm.createContext({
  state, $: (selector) => selector.endsWith(".pane") ? pane : { classList: { toggle() {} } },
  document: { querySelectorAll: () => [tab] },
  ResizeObserver: class { observe() {} },
  renderTimes: () => { shownTimes++; },
  pageList(items, { start }) { assert.equal(items, list); assert.equal(start, 0); paged++; },
  esc: (text) => text.replaceAll("<", "&lt;"),
});
const run = (source) => vm.runInContext(source, context);
run(fs.readFileSync("dossier.js", "utf8"));
run('dossierTab = "times"; renderDossier();');
assert.equal(tab.textContent, "사건기록부");
assert.match(pane.innerHTML, /아직 기록된 사건이 없습니다/);
state.chronicle.push({ time: null, summary: "<기록>", source: "scene" });
pane.querySelector = () => list;
context.pageAt = () => 0;
run("renderDossier()");
assert.match(pane.innerHTML, /시각 미상.*현장.*&lt;기록>/s);
assert.equal(paged, 1);
state.whereabouts.slots.push({});
run("renderDossier()");
assert.equal(tab.textContent, "시간표");
assert.equal(shownTimes, 1);
state.format = "world";
state.whereabouts.slots = [];
run("renderDossier()");
assert.equal(tab.textContent, "시간표");
assert.equal(shownTimes, 2);
""")


@pytest.mark.parametrize("dismiss", ["click", "Enter", "Space", "skip"])
def test_story_recap_precedes_trial_and_releases_all_dismissals(dismiss):
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const trace = [];
const parts = {};
const $ = (selector) => parts[selector] ??= {
  hidden: true, offsetParent: {}, style: { setProperty() {} },
  classList: { contains: () => false, remove() {}, toggle() {} },
};
const go = $("#chronicle-recap .go");
go.click = () => go.onclick?.();
go.focus = () => {};
const recap = $("#chronicle-recap");
recap.querySelector = (selector) => $(`#chronicle-recap ${selector}`);
const listeners = new Map();
const state = {
  version: 1, phase: "debate", step: process.argv[2] === "Space" ? "bridge" : "trial_opening", debate_index: 0,
  chronicle: [{ time: "자정", place: "홀", summary: "확인한 기록", source: "card" }],
};
const context = vm.createContext({
  $, state, cutSwap: null, mode: "scene", clearTimeout() {}, clearStage() {},
  renderTrack() {}, playScene() {}, resolveMusicScene: (scene) => scene, BEAT_KIND: { debate: "논의" }, logScene() {},
  pauseClock: async () => trace.push("pause"),
  splash: async (title) => trace.push(title),
  document: { createElement: () => ({ setAttribute() {} }), querySelectorAll: () => [] },
  addEventListener: (event, fn) => listeners.set(event, fn),
  sprite: () => "", esc: (text) => text, getComputedStyle: () => ({}),
  requestAnimationFrame() {}, logOpen: () => false, ResizeObserver: class { observe() {} },
});
$("#stage").append = () => {};
const run = (source) => vm.runInContext(source, context);
for (const name of ["skip.js", "dossier.js", "story.js", "keys.js"]) run(fs.readFileSync(name, "utf8"));
context.trace = trace;
run('playStoryRun = async () => trace.push("opening"); storyAct = async () => {};');
let finished = false;
process.on("beforeExit", () => assert.ok(finished, "recap did not finish"));
(async () => {
  const showing = run("renderStory()");
  await new Promise(setImmediate);
  assert.equal(recap.hidden, false);
  assert.match($("#chronicle-recap .list").innerHTML, /자정.*홀.*증거.*확인한 기록/s);
  assert.deepEqual(trace, ["pause"]);
  assert.equal($("#skip").hidden, false);
  const dismiss = process.argv[2];
  if (dismiss === "click") go.click();
  else if (dismiss === "skip") $("#skip").onclick();
  else listeners.get("keydown")({ key: dismiss === "Space" ? " " : dismiss, code: dismiss, preventDefault() {} });
  await showing;
  assert.equal(recap.hidden, true);
  assert.equal(go.onclick, null);
  assert.equal($("#skip").hidden, true);
  assert.deepEqual(trace, ["pause", "재판 개시", "opening"]);
  run("reachedPick()");
  await run("renderStory()");
  assert.deepEqual(trace, ["pause", "재판 개시", "opening", "opening"]);
  finished = true;
})().catch((error) => { console.error(error); process.exitCode = 1; });
""", dismiss)


def test_story_opening_skip_stops_at_roleplay_and_retort_trims_period():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
let reached = 0;
let chipLabel = null;
let statementCb = null;
const context = vm.createContext({
  assert,
  state: {
    version: 1, phase: "table", step: "table", line_run: [],
    table_setting: { steps: [{ kind: "board" }, { kind: "start" }] },
    debate_index: 0, debate_speaker: "guest", selected_word: null,
    choices: [{ word: "약속", text: "그런 약속이 있었다", counter: "그런 약속은 적혀 있지 않다." }],
  },
  mode: "trial",
  skipping: true,
  $: () => ({ style: { setProperty() {} }, classList: { contains: () => false, remove() {}, add() {}, toggle() {} }, replaceChildren() {}, hidden: false }),
  addEventListener() {},
  showPortrait() {},
  logLine() {},
  plainText: (t) => t,
  readMs: () => 5000,
  schedule() {},
  renderPager() {},
  holdRenderedStatement() {},
  leaveRetort() {},
  drawStatement(_stmt, onWord) { statementCb = onWord; },
  showChips({ options }) { chipLabel = options[0].label; },
  playOpening: async () => {},
  reachedPick() { reached += 1; },
  async api(_path, action) {
    if (action.type === "begin_story") return { state: { ...context.state, version: 2, step: "board" } };
    return { state: { ...context.state, version: 3, phase: "scene", step: "lines" } };
  },
  accept(next) { context.state = next; },
});
vm.runInContext(fs.readFileSync("story.js", "utf8"), context);
(async () => {
  await vm.runInContext("playStoryOpening()", context);
  assert.equal(reached, 1);
  vm.runInContext("chooseStory(3)", context);
  statementCb({ fact: "약속" });
  assert.equal(chipLabel, "그런 약속은 적혀 있지 않다");
  const css = fs.readFileSync("style.css", "utf8");
  assert.match(css, /#line-cue\s*>\s*b\s*\{[^}]*word-break:\s*keep-all/s);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_printed_board_defs_stamps_crease_and_stair_link():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
let defsHtml = "";
const context = vm.createContext({
  assert,
  getDefsHtml: () => defsHtml,
  document: {
    body: {
      insertAdjacentHTML(_pos, html) { defsHtml = html; },
    },
  },
  spriteRects: () => ({ W: 8, H: 8, rects: "<rect width='8' height='8'/>" }),
  sprite: (name) => `<i>${name}</i>`,
  chipOf: (id) => `<span>${id}</span>`,
  esc: (t) => String(t),
});
vm.runInContext(fs.readFileSync("board.js", "utf8"), context);
vm.runInContext(`
  const defsHtml = getDefsHtml();
  for (const id of ["b-chk","b-wood","b-dark","b-grass","b-tile","b-carpet","b-hallway","b-stone","b-crate","b-marble","b-void","b-grid"]) {
    assert.ok(defsHtml.includes('id="' + id + '"'), "missing pattern " + id);
  }
  const board = {
    name: "Manor",
    width: 34,
    height: 22,
    rooms: [
      { id: "study", name: "서재", kind: "room", x: 6, y: 0, w: 9, h: 6 },
      { id: "pantry", name: "창고", kind: "room", x: 6, y: 13, w: 8, h: 3 },
      { id: "cellar", name: "저장고", kind: "underground", x: 6, y: 17, w: 8, h: 4 },
    ],
    openings: [
      { kind: "stairs", rooms: ["pantry", "cellar"], segment: null },
    ],
  };
  const full = renderBoard(board, "study");
  assert.ok(full.includes('viewBox="0 0 272 176"'), full);
  assert.ok(full.includes('class="board-crease"'), "missing board crease");
  assert.ok(full.includes('class="stair-link"'), "missing stair link");
  assert.ok(full.includes('fill="#ffebc3"'), "missing room stamp ink");
  assert.ok(full.includes('data-room="study"'), "missing room labels");

  const mini = evidenceMap(board, { room: "study", people: ["p1"] });
  assert.ok(!mini.includes('class="board-crease"'), "mini-map should omit board crease");
  assert.ok(!mini.includes('data-room='), "mini-map should omit full room labels");
  assert.ok(mini.includes('fill="#e9b949"'), "mini-map should highlight target room");
`, context);
""")


def test_story_combo_card_filter_and_followup_choice_ui():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const rendered = [];
const confirmed = [];
const context = vm.createContext({
  assert,
  rendered,
  confirmed,
  state: {
    version: 7,
    debate_index: 1,
    debate_speaker: "참석자",
    choices: [{ speaker: "참석자", word: "현관", text: "현관으로 들어왔어.", counter: "현관이 아니다", reactions: [] }],
    selected_word: "현관",
    combo_card: "현관 메모",
    combo_prompt: "발코니 변명을 막을 증거를 제시한다.",
    followup: null,
    evidence: [{ id: "c1", name: "현관 메모" }, { id: "c2", name: "발코니 점검표" }],
  },
  showPortrait: () => {},
  renderChoices: (items, onPick, opts) => { rendered.push({ items, onPick, opts }); },
  confirmAction: (tag, title, action) => { confirmed.push({ tag, title, action }); },
});
vm.runInContext(fs.readFileSync("story.js", "utf8"), context);
vm.runInContext(`
  chooseStory(7);
  assert.equal(rendered.length, 1);
  assert.equal(JSON.stringify(rendered[0].items.map((x) => x.title)), JSON.stringify(["발코니 점검표"]));
  assert.equal(rendered[0].opts.cards, true);
  assert.equal(rendered[0].opts.head, undefined);

  state.combo_card = null;
  state.selected_word = null;
  state.followup = {
    prompt: "진범은 누구인가?",
    options: [
      { index: 0, label: "안내원", person: "p2" },
      { index: 1, label: "참석자", person: "p3" },
    ],
  };
  chooseStory(7);
  assert.equal(rendered.length, 2);
  assert.equal(rendered[1].opts.head, "진범은 누구인가?");
  assert.equal(
    JSON.stringify(rendered[1].items.map((x) => [x.title, x.person, x.key])),
    JSON.stringify([["안내원", true, "p2"], ["참석자", true, "p3"]]),
  );
  rendered[1].onPick(rendered[1].items[1]);
  assert.equal(
    JSON.stringify(confirmed[0]),
    JSON.stringify({ tag: "추궁", title: "참석자", action: { type: "followup", version: 7, option: 1 } }),
  );
`, context);
""")


def test_story_dossier_unifies_entries_under_single_evidence_group():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const pane = {
  innerHTML: "",
  querySelector: (sel) => sel === ".book" ? { clientWidth: 600, clientHeight: 400 } : sel === ".detail" ? {} : { querySelector: () => null },
  querySelectorAll: () => [],
};
const context = vm.createContext({
  assert,
  pane,
  state: {
    format: "story",
    board: { rooms: [{ id: "parlor", name: "응접실" }] },
    evidence: [
      { id: "c1", kind: "item", name: "검시 메모", image: "/items/body_note" },
      { id: "c2", kind: "place", name: "문턱 바닥 사진", subject: "parlor" },
      { id: "c3", kind: "record", name: "회랑 통과 진술", speaker: "p5" },
    ],
  },
  ResizeObserver: class { observe() {} },
  matchMedia: () => ({ matches: false }),
  markEntryRead: () => {},
  isUnread: () => false,
  fitCards: () => true,
  pageList: () => {},
  entryCard: (_s, e) => `<div class="card">${e.name}</div>`,
  pixImg: (src) => `<img src="${src}">`,
  faceToken: (id) => `<i>${id}</i>`,
  sprite: (n) => `<i>${n}</i>`,
  esc: (t) => String(t),
  $: () => ({ hidden: true }),
  document: { querySelectorAll: () => [] },
});
vm.runInContext(fs.readFileSync("dossier.js", "utf8"), context);
vm.runInContext(`
  renderEntries(pane);
  assert.equal((pane.innerHTML.match(/kind-head/g) || []).length, 1);
  assert.ok(pane.innerHTML.includes(">증거</span><b>3</b>"), pane.innerHTML);
  assert.ok(pane.innerHTML.includes(">문턱 바닥 사진</span>"), pane.innerHTML);
  assert.ok(!pane.innerHTML.includes(">물건</span>") && !pane.innerHTML.includes(">현장</span>"), pane.innerHTML);
`, context);
""")


