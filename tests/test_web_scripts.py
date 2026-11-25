import re
import shutil
import subprocess
from collections import defaultdict

import pytest

from culprit.server import WEB_DIR


def test_an_investigation_pile_shows_one_card_and_keeps_its_states():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = vm.createContext({
  assert, state: { card_back: "/card-back", evidence: [{ id: "found" }] },
  addEventListener() {}, esc: (text) => text,
  sprite: (name) => `<i>${name}</i>`, entryIcon: (entry) => `<i>${entry.id}</i>`,
});
vm.runInContext(fs.readFileSync("investigation.js", "utf8"), context);
vm.runInContext(`
  const pile = { id: "pile", name: "Pile", available: true, flipped: false };
  const down = pileHtml(pile);
  assert.equal((down.match(/class="card"/g) || []).length, 1);
  assert.match(down, /ready.*src="\\/card-back"/);
  assert.doesNotMatch(down, / disabled/);
  assert.match(pileHtml({ ...pile, available: false }), /locked.* disabled/);
  assert.match(pileHtml({ ...pile, flipped: true, cards: ["found"] }), /flipped.* disabled.*up"><i>found/);
  assert.match(pileHtml({ ...pile, flipped: true, cards: [] }), /flipped.* disabled.*<i>slot/);
  state.card_back = null;
  assert.match(pileHtml(pile), /class="card"><i>card/);
`, context);
""")


def test_the_pack_frame_uses_the_printed_back_s_dot_grid_when_available():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const frame = { image: "/card-front", slice: 4 };
const props = {};
const dataset = {};
const context = vm.createContext({
  document: { documentElement: { dataset, style: { setProperty: (key, value) => { props[key] = value; } } } },
  sourceImage: (src) => ({
    async decode() {},
    naturalWidth: src === "/card-back" ? 23 : 9,
    naturalHeight: src === "/card-back" ? 32 : 9,
  }),
});
vm.runInContext(fs.readFileSync("cards.js", "utf8"), context);
(async () => {
  await vm.runInContext("loadCardFront({})", context);
  assert.deepEqual(dataset, {});
  context.state = { card_front: frame };
  await vm.runInContext("loadCardFront(state)", context);
  assert.equal(dataset.cardFront, "");
  assert.deepEqual(props, { "--card-front-image": 'url("/card-front")', "--card-front-slice": 4 });
  context.state.card_back = "/card-back";
  await vm.runInContext("loadCardFront(state)", context);
  assert.equal(dataset.cardFront, "printed");
  assert.equal(props["--card-back-cols"], 23);
  assert.equal(props["--card-back-rows"], 32);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")

# The page loads its scripts as classic scripts (index.html), so their top-level names share one global scope.
# A `const`, `let` or `class` named like a declaration in another script is a SyntaxError that stops the whole
# later script before any of it runs, and a second `function` of a name silently replaces the first. The
# scripts declare their top-level names at the start of a line and nothing else does, so a line that starts
# with a declaration keyword is a top-level declaration.
DECLARATION = re.compile(r"^(?:async\s+)?(?:function\*?|const|let|var|class)\b(.*)")
NAME = re.compile(r"\s*([A-Za-z_$][\w$]*)")


def page_scripts():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    return re.findall(r'<script src="/([\w-]+\.js)"></script>', html)


def top_level_names(script):
    for number, line in enumerate((WEB_DIR / script).read_text(encoding="utf-8").splitlines(), 1):
        declared = DECLARATION.match(line)
        if not declared:
            continue
        name = NAME.match(declared.group(1))
        # A destructuring declaration would hide its names from this check, so the check refuses one.
        assert name, f"{script}:{number} declares a pattern, not a name: {line}"
        yield name.group(1)


def test_the_page_loads_every_script_it_names():
    scripts = page_scripts()
    assert scripts
    for script in scripts:
        assert (WEB_DIR / script).is_file(), script


def test_no_top_level_name_is_declared_twice_across_the_pages_scripts():
    where = defaultdict(list)
    for script in page_scripts():
        for name in top_level_names(script):
            where[name].append(script)
    assert {name: files for name, files in where.items() if len(files) > 1} == {}


def test_story_curtain_sits_between_the_dialogue_and_intertitle_layers():
    html = (WEB_DIR / "index.html").read_text()
    assert html.index('id="stage"') < html.index('id="dialogue"') < html.index('id="scene-curtain"') < html.index('id="flash"')
    css = (WEB_DIR / "style.css").read_text()
    curtain = re.search(r"(?m)^#scene-curtain\s*\{([^}]+)\}", css)[1]
    assert all(rule in curtain for rule in ("inset: 0", "background: #000", "opacity: 0", "pointer-events: none"))
    assert "#scene-curtain.active { opacity: 1; }" in css
    assert '#stage:is(.at-table, .titled) #scene-curtain' in css
    assert ':where(html[data-motion="reduce"]) #scene-curtain { transition: none; }' in css
    def layer(selector, sheet):
        return int(re.search(rf"(?m)^{selector}\s*\{{[^}}]*z-index:\s*(\d+)", sheet)[1])

    hud = (WEB_DIR / "hud.css").read_text()
    assert layer("#dialogue", css) < layer("#scene-curtain", css) < layer("#flash", css)
    assert all(layer("#scene-curtain", css) < layer(control, hud) for control in ("#skip", "#auto"))


def test_story_room_transition_waits_for_black_and_decoded_art_and_can_be_skipped():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const flush = () => new Promise(setImmediate);
const deferred = () => {
  let done;
  const promise = new Promise((resolve) => { done = resolve; });
  return { promise, done };
};
function fixture({ reduce = false, intertitle = { title: "Next room" } } = {}) {
  const waits = new Map();
  const images = [];
  const observers = new Set();
  const elements = new Map();
  const element = (selector) => {
    if (!elements.has(selector)) {
      const classes = new Set();
      elements.set(selector, {
        hidden: true, children: [], classes, duration: null,
        classList: {
          add: (name) => classes.add(name), remove: (name) => classes.delete(name),
          contains: (name) => classes.has(name),
          toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
        },
        style: { setProperty: (_key, value) => { element(selector).duration = value; } },
        replaceChildren(...children) { this.children = children; },
        append(child) { this.children.push(child); },
      });
    }
    return elements.get(selector);
  };
  const curtain = element("#scene-curtain");
  const flash = element("#flash");
  const dialogue = element("#dialogue");
  const background = element("#scene-bg");
  const portrait = element("#portrait");
  const cue = element("#line-cue");
  const stage = element("#stage");
  const skip = element("#skip");
  const closed = () => curtain.classes.has("active");
  const fades = [];
  curtain.getAnimations = () => {
    const animation = deferred();
    fades.push({ closed: closed(), duration: curtain.duration, ...animation });
    return [{ finished: animation.promise }];
  };
  let runs = 0;
  const context = vm.createContext({
    $: element, logScene() {}, layoutHud() {}, isInner: () => false,
    reducedMotion: () => reduce,
    document: { createElement: () => element(Symbol()), documentElement: {} },
    MutationObserver: class {
      constructor(callback) { this.callback = callback; }
      observe() { observers.add(this.callback); }
      disconnect() { observers.delete(this.callback); }
    },
    state: { version: 1, phase: "scene", step: "lines", background: "/backgrounds/room", intertitle, line_run: [] },
    Image: class {
      decode() {
        const image = deferred();
        images.push(image);
        return image.promise;
      }
    },
    setTimeout(done, ms) { assert.ok(!waits.has(ms)); waits.set(ms, done); return ms; },
    clearTimeout(ms) { waits.delete(ms); },
    showPortrait() { portrait.replaceChildren(); },
    async playLines() { runs++; },
  });
  for (const script of ["skip.js", "story.js"]) {
    vm.runInContext(fs.readFileSync(script, "utf8"), context, { filename: script });
  }
  dialogue.hidden = false;
  cue.hidden = false;
  portrait.append("previous portrait");
  return { context, closed, curtain, flash, dialogue, portrait, cue, skip, background, stage, waits, images, fades,
    run: () => context.playStoryScene(), runs: () => runs,
    reduce() { reduce = true; for (const callback of observers) callback(); },
  };
}
const watchdog = setTimeout(() => { throw new Error("Room transition did not finish"); }, 3000);
(async () => {
  const f = fixture();
  const played = f.run();
  assert.deepEqual(f.fades.map(({ closed, duration }) => [closed, duration]), [[true, "750ms"]]);
  assert.equal(f.dialogue.hidden, false);
  assert.equal(f.portrait.children.length, 1);
  assert.equal(f.cue.hidden, true);
  assert.equal(f.skip.hidden, false);
  assert.equal(f.images.length, 0);
  f.fades[0].done();
  await flush();
  assert.equal(f.dialogue.hidden, true);
  assert.equal(f.portrait.children.length, 0);
  assert.equal(f.images.length, 1);
  f.waits.get(140)();
  await flush();
  assert.equal(f.flash.hidden, true);
  assert.equal(f.closed(), true);
  f.images[0].done();
  await flush();
  assert.equal(f.background.children[0].src, "/backgrounds/room");
  assert.equal(f.flash.hidden, false);
  assert.equal(f.flash.duration, "2400ms");
  f.flash.onclick?.();
  await flush();
  assert.equal(f.flash.hidden, false);
  assert.equal(f.closed(), true);
  f.waits.get(2400)();
  await flush();
  assert.equal(f.flash.hidden, true);
  assert.deepEqual(f.fades.map(({ closed, duration }) => [closed, duration]), [[true, "750ms"], [false, "800ms"]]);
  assert.equal(f.dialogue.hidden, true);
  assert.equal(f.runs(), 0);
  f.fades[1].done();
  await played;
  await f.run();
  assert.equal(f.runs(), 2);
  assert.equal(f.fades.length, 2);
  assert.equal(f.waits.size, 0);
  assert.equal(f.closed(), false);

  for (const phase of ["already skipping", "closing", "loading", "title", "opening", "reduced", "reduce during title", "room only", "table"]) {
    const t = fixture({ reduce: phase === "reduced", intertitle: phase === "room only" ? null : undefined });
    if (phase === "table") {
      t.context.state.step = "scenario";
      t.stage.classList.add("at-table");
    }
    if (phase === "already skipping") vm.runInContext("skipping = true", t.context);
    const played = t.run();
    if (["loading", "title", "opening", "reduce during title", "room only"].includes(phase)) {
      t.fades[0].done();
      await flush();
      t.waits.get(140)();
      await flush();
    }
    if (["title", "opening", "reduce during title", "room only"].includes(phase)) {
      t.images[0].done();
      await flush();
      assert.equal(t.flash.hidden, phase === "room only");
    }
    if (phase === "opening") {
      t.waits.get(2400)();
      await flush();
    }
    if (phase === "reduce during title") t.reduce();
    if (["closing", "loading", "title", "opening"].includes(phase)) t.skip.onclick();
    if (phase === "room only") t.fades[1].done();
    await flush();
    assert.equal(t.closed(), false, phase);
    assert.equal(t.flash.hidden, true, phase);
    assert.equal(t.waits.size, 0, phase);
    if (["already skipping", "reduced", "table"].includes(phase)) assert.equal(t.fades.length, 0, phase);
    if (phase === "table") assert.equal(t.images.length, 0);
    else t.images[0].done();
    await played;
    assert.equal(t.runs(), 1, phase);
  }
})().catch((error) => { console.error(error); process.exitCode = 1; }).finally(() => clearTimeout(watchdog));
""")


@pytest.mark.parametrize("skip", ["play", "skip"])
def test_story_opening_uses_the_table_through_the_start_then_shows_the_intertitle(skip):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-", skip], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const steps = ["welcome", "board", "scenario", "roles", "win", "start"];
const screen = { atTable: false, boxHidden: true };
const sceneClasses = new Set();
const stage = { classList: {
  contains: (name) => sceneClasses.has(name),
  add: (name) => { sceneClasses.add(name); if (name === "at-table") screen.atTable = true; },
  remove: (name) => { sceneClasses.delete(name); if (name === "at-table") screen.atTable = false; },
}};
const cue = { replaceChildren() {} };
const portrait = { classList: { remove() {} } };
let curtainActive = true;
const curtain = { style: { setProperty() {} }, classList: { toggle: (_name, active) => { curtainActive = active; } } };
const box = { get hidden() { return screen.boxHidden; }, set hidden(value) { screen.boxHidden = value; } };
const trace = [];
const shouldSkip = process.argv[2] === "skip";
const logSkipped = (lines) => trace.push(...lines.map(({ text }) => "skipped " + text));
const tableSetting = { steps: steps.map((kind) => ({
  kind, lines: ["welcome", "win", "start"].includes(kind) ? [{ text: kind }] : [],
})) };
tableSetting.steps.find((step) => step.kind === "roles").before = [{ text: "draw a role" }];
const context = vm.createContext({
  assert, box, screen, steps, trace, shouldSkip, skipping: false, isCurtainActive: () => curtainActive,
  logSkipped,
  document: { getElementById: () => box },
  ResizeObserver: class { observe() {} },
  $: (sel) => ({ "#line-cue": cue, "#scene-curtain": curtain, "#dialogue": box, "#portrait": portrait }[sel] || stage),
  showPortrait() {}, inTalk: (play) => play(), logScene() {}, reducedMotion: () => false,
  layoutHud() {}, isInner: (line) => line.inner === true,
  standBox: async (_s, place) => { assert.equal(place, null); trace.push("clear"); },
  state: { phase: "table", step: "table", version: 0, table_setting: tableSetting },
  accept(next) { context.state = next; },
  api: async (_path, action) => {
    assert.equal(action.version, context.state.version);
    const version = action.version + 1;
    assert.equal(action.type, version === 1 ? "begin_story" : [4, 8].includes(version) ? "advance_lines" : "next");
    if (version === 4) assert.equal(action.count, 2);
    if (version === 8) assert.equal(action.count, 1);
    const step = ["welcome", "board", "scenario", "roles", "win", "start", "lines", "piles"][version - 1];
    const phase = step === "lines" ? "scene" : "table";
    if (phase === "scene") assert.deepEqual(screen, { atTable: false, boxHidden: true });
    const line_run = step === "scenario" ? [{ text: "scene line 1" }, { text: "scene line 2" }] :
      phase === "scene" ? [{ text: "role play" }] : [];
    return { state: { phase, step, version, line: line_run[0] || null, line_run, table_setting: tableSetting,
      intertitle: phase === "scene" ? { time_label: "자정", place: "홀" } : null } };
  },
  playLines: async (lines, options) => {
    if (lines[0].text === "scene line 1") {
      assert.equal(lines.length, 2);
      assert.equal(options.relay, false);
    }
    if (context.skipping) return logSkipped(lines);
    for (const { text } of lines) {
      assert.equal(screen.atTable, text !== "role play");
      assert.equal(sceneClasses.has("story-scene"), text === "role play");
      trace.push(text);
    }
  },
});
for (const name of ["opening.js", "story.js"]) {
  vm.runInContext(fs.readFileSync(name, "utf8"), context, { filename: name });
}
vm.runInContext(`
  assert.equal(TABLE_STEPS.roles, drawRoles);
  for (const step of steps) TABLE_STEPS[step] = async () => {
    box.hidden = false;
    trace.push(step);
    if (step === "board" && shouldSkip) skipping = true;
  };
  openingTap = async () => {};
  fadeSceneCurtain = async () => {};
  pauseStoryMotion = async () => {};
  showStoryIntertitle = async ({ time_label, place }) => {
    if (skipping) return;
    assert.equal(screen.atTable, false);
    trace.push(time_label + " · " + place);
  };
  (async () => {
    await playStoryOpening();
    assert.equal(isCurtainActive(), false);
    await requestStoryAction(await playStoryScene());
    assert.deepEqual(Array.from(trace), shouldSkip ? [
      "welcome", "welcome", "board", "skipped scene line 1", "skipped scene line 2", "skipped draw a role",
      "skipped win", "skipped start", "clear", "skipped role play",
    ] : [
      "welcome", "welcome", "board", "scenario", "scene line 1", "scene line 2",
      "draw a role", "roles", "win", "win", "start", "start", "clear", "자정 · 홀", "role play",
    ]);
  })();
`, context).catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_dealt_roles_show_only_the_players_card():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = vm.createContext({
  document: { getElementById() {} },
  ResizeObserver: class { observe() {} },
  sprite: (name) => `<i>${name}</i>`,
  portraitBox: () => "",
  esc: (text) => text.replaceAll("<", "&lt;").replaceAll(">", "&gt;"),
});
for (const name of ["cards.js", "opening.js"]) vm.runInContext(fs.readFileSync(name, "utf8"), context);
for (const card_back of [null, "/back.png"]) {
  context.state = {
    cast: { p1: { name: "Player" }, p2: { name: "<Guest>" }, p3: { name: "Host" } },
    player: { id: "p1", role: "citizen" }, suspects: ["p2", "p1", "p3"], card_back,
  };
  const html = vm.runInContext("rolesHtml(state)", context);
  assert.equal([...html.matchAll(/class="flip /g)].length, 1);
  assert.match(html, /^<div class="op-row"><div class="flip shown/);
  assert.match(html, /Player.*시민/);
  assert.doesNotMatch(html, /Guest|Host/);
}
""")


def test_story_investigation_splash_precedes_the_first_board_once_per_run():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const trace = [];
const board = { phase: "investigation", step: "piles", debate_index: 0, version: 11 };
const opening = { phase: "table", step: "start", table_setting: { steps: [{ kind: "start" }] } };
const context = vm.createContext({
  assert, trace, board, opening, state: board, addEventListener() {}, clearTimeout() {}, cutSwap: null,
  showPortrait() {}, clearStage() {}, renderTrack() {}, logScene() {}, playScene() {}, reachedPick() {},
  resolveMusicScene: (scene) => scene,
  async playOpening() {},
  async splash(text) { await Promise.resolve(); trace.push(text); },
  async investigate() {
    trace.push("board " + context.state.debate_index);
    context.state = { phase: "debate", step: "choosing", version: context.state.version + 1 };
  },
  async resumeClock() {},
});
vm.runInContext(fs.readFileSync("story.js", "utf8"), context);
vm.runInContext(`
  chooseStory = () => {};
  clearStoryRoom = () => {};
  advanceStory = async () => { state = board; };
  (async () => {
    setupStory(); // The page attached to a board the player was already using.
    await renderStory();
    assert.deepEqual(Array.from(trace), ["board 0"]);
    for (let run = 0; run < 2; run += 1) {
      trace.length = 0;
      state = opening;
      await playStoryOpening();
      await renderStory();
      state = board;
      await renderStory();
      state = { ...board, debate_index: 1 };
      await renderStory();
      assert.deepEqual(Array.from(trace), ["수사 개시", "board 0", "board 0", "board 1"]);
    }
  })();
`, context).catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_story_pile_and_debate_play_each_line_run_once_before_advancing():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const trace = [];
const classes = new Set();
const stage = { classList: {
  add(name) { classes.add(name); trace.push(name); },
  remove(name) { classes.delete(name); trace.push(`clear ${name}`); },
  contains: (name) => classes.has(name),
}};
const cue = { replaceChildren() {} };
const portrait = { classList: { remove() {} } };
let curtainActive = false;
const curtain = { style: { setProperty() {} }, classList: { toggle: (_name, active) => { curtainActive = active; } } };
const pile = {
  version: 10, phase: "scene", step: "lines", active_pile: "pile",
  line: { kind: "talk", text: "look" }, line_run: [{ text: "look" }, { text: "found" }],
};
const debate = {
  version: 15, phase: "debate", step: "responding", debate_index: 0,
  line: { kind: "counter", text: "no" }, line_run: [{ text: "no" }, { text: "why" }],
};
const trialOpening = { ...debate, version: 12, step: "trial_opening", line_run: [{ text: "ready" }, { text: "yes" }] };
const bridge = { ...debate, version: 13, step: "bridge", line_run: [{ text: "first topic" }] };
const opening = { ...debate, version: 14, step: "opening", line: null, line_run: [] };
const actions = [
  [{ type: "advance_lines", version: 10, count: 2 }, { ...pile, version: 11, step: "revealed", new_evidence: ["card"] }],
  [{ type: "next", version: 11 }, { version: 12, phase: "investigation" }],
  [{ type: "advance_lines", version: 12, count: 2 }, bridge],
  [{ type: "advance_lines", version: 13, count: 1 }, opening],
  [{ type: "next", version: 14 }, { ...debate, step: "choosing", selected_word: null }],
  [{ type: "advance_lines", version: 15, count: 2 }, { ...debate, version: 16, step: "choosing", selected_word: null }],
];
const context = vm.createContext({
  assert, trialOpening, debate, trace, actions, state: pile, isCurtainActive: () => curtainActive,
  $: (sel) => ({ "#line-cue": cue, "#portrait": portrait, "#scene-curtain": curtain }[sel] || stage),
  layoutHud() {}, showPortrait() {}, isInner: (line) => line.inner === true,
  stopCycle() {}, clearStage() {}, logScene() {}, playScene() {}, reachedPick() {}, renderTrack() {},
  resolveMusicScene: (scene) => scene,
  clearTimeout() {}, cutSwap: null, BEAT_KIND: { debate: "debate" }, BEAT_SPLASH: { debate: "논의 개시" },
  async splash(text) { trace.push(text); },
  accept(next) { context.state = next; },
  async api(path, action) {
    assert.equal(path, "/api/act");
    const [expected, next] = actions.shift();
    assert.deepEqual({ ...action }, expected);
    trace.push(action.type);
    return { state: next };
  },
  async playLines(lines, { relay, holdLast }) {
    assert.equal(relay, false);
    assert.equal(holdLast, context.state.phase === "scene");
    trace.push(lines.map(({ text }) => text).join(","));
  },
  async drawEntries(entries) { trace.push(...entries); curtainActive = true; },
  async resumeClock() { assert.equal(curtainActive, false); trace.push("resume"); },
});
vm.runInContext(fs.readFileSync("story.js", "utf8"), context, { filename: "story.js" });
vm.runInContext(`
  chooseStory = () => trace.push("choose");
  (async () => {
    await playStoryPile({ result: "scene" }, {});
    assert.equal(isCurtainActive(), false);
    state = trialOpening;
    await renderStory();
    state = debate;
    await renderStory();
    assert.deepEqual(Array.from(trace), [
      "story-scene", "look,found", "advance_lines", "clear story-scene", "card", "next",
      "재판 개시", "ready,yes", "advance_lines", "first topic", "advance_lines",
      "논의 개시", "next", "resume", "choose", "no,why", "advance_lines", "resume", "choose",
    ]);
    assert.equal(actions.length, 0);
  })();
`, context).catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_story_laps_show_each_speaker_and_reopen_with_or_without_monologue():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const trace = [];
const logged = new Map();
const panel = { hidden: false };
const context = vm.createContext({
  assert, trace, panel, mode: "trial",
  state: {
    format: "story", version: 1, debate_index: 0, debate_speaker: "guest", selected_word: null,
    choices: [
      { word: "door", text: "the door", speaker: "witness", reactions: [
        { speaker: "guest", text: "really?" }, { speaker: "player", text: "go on" },
      ] },
      { word: "window", text: "the window", reactions: [{ speaker: "witness", text: "I see" }] },
    ],
    loop_lines: [{ speaker: "player", text: "steady", inner: true }, { speaker: "player", text: "breathe", inner: true }],
  },
  BEAT_SPLASH: { debate: "논의 개시" },
  addEventListener() {},
  $: (selector) => { assert.equal(selector, "#panel"); return panel; },
  plainText: (text) => text,
  logLine(line, { once }) { if (!logged.has(once)) logged.set(once, line.speaker); },
  async pauseClock() {
    assert.equal(panel.hidden, true);
    assert.equal(context.mode, "scene");
    trace.push("pause");
  },
  async splash(text) { trace.push(text); },
  async resumeClock() { trace.push("resume"); },
});
for (const name of ["debate.js", "story.js"]) {
  vm.runInContext(fs.readFileSync(name, "utf8"), context, { filename: name });
}
vm.runInContext(`
  let timer, pager, delay;
  drawStatement = (line) => { panel.hidden = false; trace.push("statement " + line.speaker + " " + line.id); };
  sayLine = (line) => trace.push((line.inner ? "thought " : "reaction ") + line.speaker + " " + line.text);
  renderPager = (_, controls) => { pager = controls; };
  schedule = (ms, next) => { delay = ms; timer = next; };
  stopCycle = () => { timer = null; };
  (async () => {
    assert.equal(DEBATE_PACE, 1);
    chooseStory(state.version);
    assert.equal(delay, 6000);
    assert.equal(pager.active, 0);
    timer();
    assert.equal(delay, 3500);
    assert.equal(pager.active, 0);
    pager.next();
    advance();
    assert.equal(pager.active, 1);
    pager.next();
    timer();
    assert.equal(pager.active, -1);
    assert.equal(delay, 5000);
    await advance();
    assert.equal(pager.active, 0);
    assert.equal(mode, "trial");
    assert.deepEqual(Array.from(trace), [
      "statement witness door", "reaction guest really?", "reaction player go on",
      "statement guest window", "reaction witness I see", "thought player steady",
      "pause", "논의 개시", "resume", "statement witness door",
    ]);
    for (let i = 0; i < 2; i += 1) {
      pager.select(1);
      pager.next();
      pager.next();
      assert.equal(trace.at(-1), "thought player breathe");
      await pager.next();
    }
    assert.equal(pager.active, 0);
    state.loop_lines = [];
    trace.length = 0;
    pager.select(1);
    pager.next();
    await pager.next();
    assert.deepEqual(Array.from(trace), [
      "statement guest window", "reaction witness I see", "pause", "논의 개시", "resume", "statement witness door",
    ]);
    splash = async (text) => {
      trace.push(text);
      state = { ...state, version: state.version + 1 };
    };
    pager.select(1);
    pager.next();
    trace.length = 0;
    await pager.next();
    assert.deepEqual(Array.from(trace), ["pause", "논의 개시"]);
    assert.equal(panel.hidden, true);
  })();
`, context).then(() => {
  assert.deepEqual([...logged], [
    ["story:0:door", "witness"], ["story:0:door:reaction:0", "guest"], ["story:0:door:reaction:1", "player"],
    ["story:0:window", "guest"], ["story:0:window:reaction:0", "witness"], ["story:0:loop:0", "player"],
    ["story:0:loop:1", "player"],
  ]);
}).catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_story_uses_the_retort_column_then_penalty_or_lead_before_cards():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const trace = [];
const actions = [];
const logged = new Map();
const elements = new Map();
function element() {
  return {
    hidden: false, children: [], style: { setProperty() {} }, dataset: {},
    classList: {
      add(name) { trace.push(name); },
      remove(name) { trace.push("clear " + name); },
      contains: () => false,
      toggle() {},
    },
    append(child) { trace.push(child.textContent + " " + child.className); },
    querySelector(selector) { return $(selector); },
    replaceChildren(...children) { this.children = children; },
  };
}
function $(selector) {
  if (!elements.has(selector)) elements.set(selector, element());
  return elements.get(selector);
}
const choosing = {
  version: 5, format: "story", phase: "debate", step: "choosing", selected_word: null, debate_index: 0,
  debate_speaker: "guest", choices: [
    { word: "red", text: "the red word", counter: "a retort" },
    { word: "pink", text: "the pink word", speaker: "witness", counter: "another retort" },
  ],
  player: { id: "player" }, evidence: [{ id: "e1", kind: "record", name: "card", description: "a clue" }],
};
const context = vm.createContext({
  assert, trace, actions, choosing, logged, state: choosing, $,
  document: { createElement: element, querySelectorAll: () => [], getElementById: (id) => $("#" + id) },
  mode: "scene", addEventListener() {}, clearTimeout() {},
  releaseLine() {}, showPortrait() {}, pageList() {}, reachedPick() {}, playScene() {}, logScene() {},
  resolveMusicScene: (scene) => scene,
  person: (id) => ({ name: id }), personColor: () => "", esc: (text) => text, richNodes: (text) => [text],
  clearStage() { $("#rebut").hidden = true; },
  BEAT_KIND: { debate: "debate" }, BEAT_SPLASH: { debate: "start debate", evidence: "present evidence" },
  async splash(text, kind) { trace.push(kind ? text + " " + kind : text); },
  playSfx(name) { trace.push(name); },
  setTimeout() {}, renderTrack() {},
  async pauseClock() { trace.push("pause"); },
  async resumeClock() { trace.push("resume"); },
  async shatterKeyword(debate, statement, word) {
    assert.equal(debate, "story:0");
    assert.equal(word, "pink");
    trace.push("shatter " + statement.speaker);
  },
  logLine(statement, { once }) { logged.set(once, statement.segments.find((seg) => seg.fact).fact); },
  accept(next) { context.state = next; },
  async api(path, action) {
    assert.equal(path, "/api/act");
    actions.push({ ...action });
    if (action.type === "next") return { result: "next", state: choosing };
    if (action.type === "advance_lines") {
      const next = action.version === 6 ? { ...choosing, version: 7 }
        : { ...choosing, version: 9, selected_word: "pink" };
      return { result: "advanced", state: next };
    }
    if (action.card) return { result: "correct", state: { ...choosing, version: 10, step: "responding" } };
    if (action.word === "red") {
      const line = { kind: "talk", speaker: "guest", text: "a reply" };
      return { result: "lack", penalty_ms: 30000,
        state: { ...choosing, version: 6, step: "responding", line, line_run: [line] } };
    }
    const lead = [{ text: "show me proof" }, { text: "here it is" }];
    return { result: "break", penalty_ms: 0,
      state: { ...choosing, version: 8, step: "responding", selected_word: "pink", line: lead[0], line_run: lead } };
  },
  async playLines(lines) { trace.push(...lines.map((line) => line.text)); },
  renderChoices(cards, onPick, options) {
    assert.equal(options.cards, true);
    trace.push(cards[0].title);
  },
});
for (const name of ["debate.js", "chain.js", "story.js"]) {
  vm.runInContext(fs.readFileSync(name, "utf8"), context, { filename: name });
}
const app = fs.readFileSync("app.js", "utf8");
vm.runInContext(app.slice(app.indexOf("function showEvidenceSplash("), app.indexOf("async function sheet(")), context);
const hud = fs.readFileSync("hud.js", "utf8");
vm.runInContext(hud.slice(hud.indexOf("function flashPenalty("), hud.indexOf("function tick(")), context);
vm.runInContext(`
  let pointAt, select, held;
  drawStatement = (statement, onWord) => {
    const word = statement.segments.find((seg) => seg.fact);
    pointAt = () => onWord(word);
    document.querySelectorAll = (selector) => selector.includes(".kw")
      ? [{ dataset: { fact: word.fact }, classList: { toggle: (name, picked) => { held = picked; } } }]
      : [];
  };
  renderPager = (statements, pager) => { select = pager.select; };
  stopCycle = () => {};
  schedule = () => {};
  plainText = (text) => text;
  (async () => {
    state = { ...choosing, version: 4, step: "opening" };
    await renderStory();
    assert.deepEqual(Array.from(trace), ["start debate", "resume"]);
    assert.equal(logged.get("story:0:red"), "red");
    pointAt();
    assert.equal(actions.length, 1);
    assert.equal($("#rebut").hidden, false);
    assert.equal($("#rebut").dataset.kind, "retort");
    assert.equal(held, true);
    assert.equal($(".list").children.length, 1);
    const chip = $(".list").children[0];
    assert.equal(chip.className, "px opt paper bub");
    assert.equal(chip.innerHTML, "a retort");
    assert.equal($(".back").hidden, false);
    await $(".back").onclick();
    assert.equal($("#rebut").hidden, true);
    assert.equal(actions.length, 1);
    pointAt();
    await $(".list").children[0].onclick();
    assert.equal($("#rebut").hidden, true);
    assert.deepEqual(Array.from(trace), [
      "start debate", "resume", "pause", "bad", "hit", "hit-shake", "-30초 penalty-pop",
      "-30초 bad", "a reply", "resume",
    ]);
    select(1);
    pointAt();
    assert.equal($(".list").children[0].innerHTML, "another retort");
    await $(".list").children[0].onclick();
    assert.equal(logged.get("story:0:pink"), "pink");
    assert.deepEqual(Array.from(trace.slice(-6)), [
      "show me proof", "here it is", "pause", "present evidence", "resume", "card",
    ]);
    assert.deepEqual(JSON.parse(JSON.stringify(actions)), [
      { type: "next", version: 4 },
      { type: "pick", version: 5, word: "red", card: null },
      { type: "advance_lines", version: 6, count: 1 },
      { type: "pick", version: 7, word: "pink", card: null },
      { type: "advance_lines", version: 8, count: 2 },
    ]);
    renderStory = async () => trace.push(state.step);
    await storyAct({ type: "pick", version: 9, word: "pink", card: "card" });
    assert.deepEqual(Array.from(trace.slice(-2)), ["shatter witness", "responding"]);
  })();
`, context).catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_preloaded_portraits_are_reused_by_the_hud_and_pixel_art():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const images = [];
const element = {
  classList: { add() {}, remove() {}, toggle() {} },
  dataset: {}, style: { setProperty() {} },
  replaceChildren() {}, setAttribute() {}, querySelector() { return null; },
};
const context = vm.createContext({
  assert, images, URLSearchParams, console, performance,
  document: {
    querySelector: () => element, querySelectorAll: () => [], body: element,
    addEventListener() {}, documentElement: element,
  },
  localStorage: { getItem: () => null },
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  addEventListener() {},
  MutationObserver: class { observe() {} },
  ResizeObserver: class { observe() {} },
  Image: class {
    classList = { toggle() {} };
    constructor() { images.push(this); }
    decode() { return Promise.resolve(); }
  },
  wireDossier() {}, closeBubble() {}, resumeLog() {},
  stopCycle() {}, hideRebuttals() {}, closeDossier() {}, hideInvestigation() {}, renderTitle() {},
  location: { search: "" },
  tick() {}, requestAnimationFrame() {}, setInterval() {},
  fetch: async () => ({ json: async () => ({
    cast: { a: { name: "A", portrait: "/portraits/a" } },
    piles: [
      { kind: "person", id: "a", portrait: "/portraits/a" },
      { kind: "person", id: "b", name: "B", portrait: "/portraits/b" },
      { kind: "place", id: "room" },
    ],
  }) }),
});
for (const name of ["pixel.js", "hud.js", "app.js"]) {
  vm.runInContext(fs.readFileSync(name, "utf8"), context, { filename: name });
}
setImmediate(async () => {
  assert.deepEqual(images.map((image) => image.src), ["/portraits/a", "/portraits/b"]);
  await vm.runInContext(`
    assert.equal(face("a"), images[0]);
    assert.equal(face("b"), images[1]);
    assert.equal(face("a"), images[0]);
    itemDots = (image) => image;
    pixelArt("/portraits/b", 32).then((image) => {
      assert.equal(image, images[1]);
      assert.equal(images.length, 2);
    });
  `, context);
});
""")


def test_the_shared_hud_tracks_story_debates_and_full_game_phases():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-"], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const classes = new Set();
const stage = { classList: {
  toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
  contains: (name) => classes.has(name),
} };
const element = { setAttribute() {}, querySelector: () => null, style: { setProperty() {} },
  classList: { toggle() {} }, replaceChildren() {} };
const track = { hidden: false, dataset: {} };
const suspects = {
  hidden: false, dataset: {}, chips: [],
  set innerHTML(html) {
    this.chips = Array.from(html.matchAll(/<button[^>]*data-person="([^"]+)"/g), ([, person]) => ({
      dataset: { person }, classList: { toggle: (name, on) => { this.speaking[person] = name === "speaking" && on; } },
    }));
    this.speaking = {};
  },
  querySelectorAll: () => suspects.chips,
};
const cast = { p1: { name: "첫째" }, p2: { name: "둘째" } };
const round = { format: "story", status: "running", version: 1, debate_count: 2,
  phase: "debate", step: "choosing", debate_index: 0, suspects: Object.keys(cast), cast,
  speakers: { 둘째: { id: "p2" }, 첫째: { id: "p1" }, 손님: { id: "guest" } } };
const opened = [];
const context = vm.createContext({
  state: round, mode: "scene", renderedBeat: null, renderBeat: () => assert.fail("story beat rendered"),
  document: { documentElement: { dataset: {} }, addEventListener() {}, getElementById: (id) => nodes["#" + id],
    querySelector: (sel) => nodes[sel] || element, querySelectorAll: (sel) => sel === "#suspects .chip" ? suspects.chips : [],
    createElement: () => ({ get innerHTML() { return this.textContent; } }) },
  localStorage: { getItem: () => null }, matchMedia: () => ({ addEventListener() {} }),
  ResizeObserver: class { observe() {} }, addEventListener() {}, sprite: (name) => `<i>${name}</i>`,
  playSfx() {}, openPersonProfile: (id) => opened.push(id), clearTimeout() {}, cutSwap: null,
  clearStage() {}, playScene() {}, logScene() {}, resumeClock() {}, reachedPick() {},
  resolveMusicScene: (scene) => scene,
  async api() { return { ...round, beat: { id: "unused" } }; }, accept(next) { context.state = next; },
  async investigate() {
    assert.ok(classes.has("pre-trial"));
    assert.equal(suspects.chips.length, 0);
    assert.doesNotMatch(track.innerHTML, /class="(?:on|past)"/);
    context.state = { ...round, debate_index: 1 };
  },
});
const nodes = { "#stage": stage, "#track": track, "#suspects": suspects };
for (const name of ["hud.js", "story.js"]) vm.runInContext(fs.readFileSync(name, "utf8"), context);
const app = fs.readFileSync("app.js", "utf8");
vm.runInContext(app.slice(app.indexOf("async function poll("), app.indexOf("async function pauseClock(")), context);
let layouts = 0;
context.layoutHud = () => { layouts++; };
context.chooseStory = () => {};
(async () => {
  context.setupStory();
  assert.equal(suspects.hidden, false);
  assert.equal(track.hidden, false);
  assert.equal(layouts, 1);
  await context.renderStory();
  assert.equal(layouts, 2);
  assert.match(track.innerHTML, /^<span class="on" title="1라운드 \(1\/2\)"><i>pawn<\/i><b>1라운드<\/b><\/span><span class="" title="2라운드"><b>2<\/b><\/span>$/);
  assert.deepEqual(suspects.chips.map((chip) => chip.dataset.person), round.suspects);
  suspects.chips.forEach((chip) => chip.onclick());
  assert.deepEqual(opened, round.suspects);
  context.highlightSpeaker("둘째");
  assert.deepEqual(suspects.speaking, { p1: false, p2: true });
  assert.equal(context.personColor("둘째"), context.personColor("p2"));
  assert.equal(context.personColor("손님"), vm.runInContext("PERSON_COLORS[2]", context));
  context.state = { ...round, status: "investigating", phase: "investigation", debate_index: 1 };
  await context.renderStory();
  assert.equal(classes.has("pre-trial"), false);
  assert.match(track.innerHTML, /^<span class="past" title="1라운드"><b>1<\/b><\/span><span class="on" title="2라운드 \(2\/2\)"><i>pawn<\/i><b>2라운드/);
  assert.deepEqual(suspects.chips.map((chip) => chip.dataset.person), round.suspects);
  await context.poll();
  assert.match(track.innerHTML, /^<span class="on" title="1라운드/);
  for (const status of ["won", "lost"]) {
    context.state = { ...round, status, debate_index: 1 };
    context.renderTrack();
    assert.ok(classes.has("pre-trial"));
    assert.equal(suspects.chips.length, 0);
    assert.doesNotMatch(track.innerHTML, /class="(?:on|past)"/);
  }
  context.state = { cast, status: "running", beat: { phase: "alibi" }, phases: ["what", "alibi"] };
  context.renderTrack();
  assert.match(track.innerHTML, /^<span class="past" title="사건"><b>1<\/b><\/span><span class="on" title="알리바이 \(2\/2\)"><i>pawn<\/i><b>알리바이/);
  delete context.state.phases;
  context.renderTrack();
  assert.match(track.innerHTML, /알리바이 \(2\/6\)/);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


@pytest.mark.parametrize("status", ["won", "lost"])
@pytest.mark.parametrize("reveal", ["silent", "talking"])
def test_story_finish_turns_blank_memo_roles_face_up_until_tap_or_dialogue(status, reveal):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser scripts")
    subprocess.run([node, "-", status, reveal], cwd=WEB_DIR, check=True, text=True, input=r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const status = process.argv[2];
const talking = process.argv[3] === "talking";
const reveal = talking ? [{ speaker: "Player", text: "Those were our roles." }] : [];
const outro = status === "won" ? [{ speaker: "Player", text: "The case is closed." }] : [];
const roles = [
  { person: "p1", role: "citizen", memo: [] }, { person: "p2", role: "thief", memo: [] },
  { person: "p3", role: "murderer", memo: [] },
];
const finished = {
  format: "story", status, phase: "finished", step: "finished", finished: true,
  reveal, outro, roles, player: { id: "p1" }, cast: { p1: {}, p2: {}, p3: {} },
};
const box = { hidden: true };
let atTable = false;
let curtainActive = true;
const curtain = { style: { setProperty() {} }, classList: { toggle: (_name, active) => { curtainActive = active; } } };
const stage = { classList: {
  contains: (name) => name === "at-table" && atTable,
  add: () => { atTable = true; },
  remove: () => { atTable = false; },
}};
const trace = [];
let tap, overlay, trackStatus;
const tapReached = new Promise((resolve) => {
  tap = () => new Promise((finish) => resolve(finish));
});
const context = vm.createContext({
  state: status === "won" ? finished : { format: "story", status: "running", step: "choosing" },
  mode: "scene", // timeout may occur while the retort is open
  $: (selector) => ({ "#stage": stage, "#scene-curtain": curtain }[selector] || box),
  document: { getElementById: () => box }, addEventListener() {},
  playScene() {}, reachedPick() {}, clearTimeout() {}, cutSwap: null, clearStage() {}, logScene() {},
  renderTrack() { trackStatus = context.state.status; },
  async api(path) { assert.equal(path, "/api/state"); return finished; },
  accept(next) { context.state = next; },
  fmt: () => ["00:00", ":000"],
  overlay(html) { overlay = html; },
  async showResultBox() {},
  async standBox() {},
  cardBack: () => "card back",
  memoCard: () => "card back",
  roleCard: (_state, person, role) => person + " " + role,
  showPortrait() {},
  async playLines(lines) {
    if (lines === reveal) {
      assert.equal(atTable, true);
      assert.equal(box.hidden, false);
    }
    trace.push(...lines.map(({ text }) => text));
  },
  reducedMotion: () => true,
  ResizeObserver: class { observe() {} },
});
for (const name of ["opening.js", "story.js"]) vm.runInContext(fs.readFileSync(name, "utf8"), context);
const app = fs.readFileSync("app.js", "utf8");
vm.runInContext(app.slice(app.indexOf("async function poll("), app.indexOf("async function pauseClock(")), context);
vm.runInContext(app.slice(app.indexOf("async function finish("), app.indexOf("wireDossier();")), context);
context.layRoles = async (_box, html) => {
  // A dealt card turns automatically and leaves its front out unless held.
  assert.doesNotMatch(html, /class="flip held/);
  assert.equal([...html.matchAll(/class="flip /g)].length, roles.length);
  for (const { person, role } of roles) {
    assert.ok(html.includes('<div class="face back">card back</div><div class="face front">' + person + " " + role));
  }
  trace.push("dealt");
};
context.tap = () => {
  assert.equal(talking, false, "dialogue needs no separate tap after the cards settle");
  return tap();
};
vm.runInContext('settle = async () => trace.push("settled");', Object.assign(context, { trace }));
vm.runInContext("lay = layRoles; openingTap = tap;", context);
(async () => {
  const result = vm.runInContext(status === "won" ? "renderStory()" : "poll()", context);
  if (!talking) {
    const finishTap = await Promise.race([
      tapReached, result.then(() => { throw new Error("finished without waiting for the role reveal tap"); }),
    ]);
    assert.equal(box.hidden, false);
    assert.equal(overlay, undefined);
    finishTap();
  }
  await result;
  assert.equal(curtainActive, false);
  assert.deepEqual(trace, [...outro.map(({ text }) => text), "dealt", "settled", ...reveal.map(({ text }) => text)]);
  assert.equal(trackStatus, status);
  assert.equal(atTable, false);
  assert.equal(box.hidden, true);
  assert.match(overlay, status === "won" ? /진상 규명/ : /시간 초과/);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")
