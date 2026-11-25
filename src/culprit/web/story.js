let storyBusy = false;
let storyPanelTap = null;
let storyWordIndex = 0;
let storyCycleCount = 0;
let storyInvestigationSplashShown = false;
let storyTrialSplashShown = false;
let storyChronicleRecapShown = false;
let storyDiscoveryPhase = null;
let storyIntertitleVersion = null;
let sceneBgRequest = null;

const STORY_CURTAIN_CLOSE_MS = 750;
const STORY_CURTAIN_HOLD_MS = 140;
const STORY_INTERTITLE_MS = 2400;
const STORY_CURTAIN_OPEN_MS = 800;

function updateSceneBg(url = null) {
  if (url === (sceneBgRequest?.url ?? null)) return sceneBgRequest?.ready;
  const layer = $("#scene-bg");
  if (!url) {
    sceneBgRequest = null;
    layer.classList.remove("active");
    layer.replaceChildren();
    return;
  }

  const request = sceneBgRequest = { url };
  const image = new Image();
  image.alt = "";
  image.src = url;
  request.ready = image.decode().then(() => {
    if (sceneBgRequest !== request) return;
    layer.replaceChildren(image);
    layer.classList.add("active");
  }, (error) => {
    if (sceneBgRequest === request) {
      console.warn(`Room background failed to load: ${url}`, error);
      updateSceneBg(null);
    }
  });
  return request.ready;
}

function setSceneCurtain(active, duration = 0) {
  const curtain = $("#scene-curtain");
  curtain.style.setProperty("--scene-curtain-duration", `${duration}ms`);
  curtain.classList.toggle("active", active);
  return curtain;
}

function storyMotionEnabled() {
  return !skipping && !reducedMotion();
}

function waitForStoryMotion(start) {
  return untilSkipped((done) => {
    const motion = new MutationObserver(() => {
      if (reducedMotion()) done();
    });
    motion.observe(document.documentElement, { attributes: true, attributeFilter: ["data-motion"] });
    const stop = start(done);
    return () => {
      motion.disconnect();
      stop?.();
    };
  });
}

function fadeSceneCurtain(active, duration) {
  const curtain = setSceneCurtain(active, duration);
  return waitForStoryMotion((done) => {
    Promise.allSettled(curtain.getAnimations().map((animation) => animation.finished)).then(done);
  });
}

function pauseStoryMotion(duration, ready = Promise.resolve()) {
  return waitForStoryMotion((done) => {
    const timer = setTimeout(() => ready.then(done, done), duration);
    return () => clearTimeout(timer);
  });
}

function hideStoryDialogue() {
  $("#dialogue").hidden = true;
  $("#portrait").classList.remove("dual");
  showPortrait(null);
}

function clearStoryPresentation() {
  const stage = $("#stage");
  if (stage.classList.contains("story-scene")) {
    showStoryCue();
    hideStoryDialogue();
    stage.classList.remove("story-scene");
  }
}

function clearStoryRoom() {
  setSceneCurtain(false);
  clearStoryPresentation();
  clearDiscoveryTint();
  updateSceneBg(null);
}

function clearDiscoveryTint() {
  if (storyDiscoveryPhase !== null) $("#scene-bg").classList.remove("discovery-tint");
}

async function enterStoryRoom({ background = null }, intertitle, stage) {
  clearDiscoveryTint();
  if (!intertitle && background === (sceneBgRequest?.url ?? null)) {
    stage.classList.add("story-scene");
    return;
  }

  await inTalk(async () => {
    try {
      showStoryCue();
      if (storyMotionEnabled()) await fadeSceneCurtain(true, STORY_CURTAIN_CLOSE_MS);
      hideStoryDialogue();
      stage.classList.add("story-scene");
      const ready = updateSceneBg(background);
      if (storyMotionEnabled()) await pauseStoryMotion(STORY_CURTAIN_HOLD_MS, ready);
      if (!storyMotionEnabled()) setSceneCurtain(false);
      await ready;
      if (intertitle) await showStoryIntertitle(intertitle);
      if (storyMotionEnabled()) await fadeSceneCurtain(false, STORY_CURTAIN_OPEN_MS);
    } finally {
      setSceneCurtain(false);
    }
  });
}

function setupStory() {
  storyInvestigationSplashShown = state.phase === "investigation" || Boolean(state.active_pile) ||
    state.phase === "debate" || state.debate_index > 0;
  storyChronicleRecapShown = state.phase === "debate" && state.debate_index > 0;
  storyDiscoveryPhase = null;
  renderTrack();
}

function storyStatement(speaker, { word, text }) {
  const at = text.indexOf(word);
  return {
    id: word, speaker,
    segments: [{ text: text.slice(0, at) }, { text: word, fact: word }, { text: text.slice(at + word.length) }],
  };
}

async function showStoryIntertitle({ title, time_label, place }) {
  if (!storyMotionEnabled()) return;
  const el = $("#flash");
  const band = document.createElement("div");
  const context = [time_label, place].filter(Boolean).join(" · ");
  if (context) {
    const detail = document.createElement("div");
    detail.className = "context";
    detail.textContent = context;
    band.append(detail);
  }
  const heading = document.createElement("div");
  heading.textContent = title;
  band.append(heading);
  el.className = context ? "intertitle" : "intertitle continuation";
  el.style.setProperty("--intertitle-duration", `${STORY_INTERTITLE_MS}ms`);
  el.replaceChildren(band);
  el.hidden = false;
  try {
    await pauseStoryMotion(STORY_INTERTITLE_MS);
  } finally {
    el.hidden = true;
  }
}

async function playDiscoveryBeat(label) {
  storyDiscoveryPhase = state.phase;
  if (typeof music !== "undefined") music.pause();
  $("#scene-bg").classList.add("discovery-tint");
  if (!storyMotionEnabled()) return;

  $("#dialogue").hidden = true;
  showStoryCue();
  const stage = $("#stage");
  const flash = $("#flash");
  try {
    if (typeof playSfx === "function") playSfx("discovery");
    const band = document.createElement("div");
    band.textContent = label || "사건 발생";
    flash.className = "discovery";
    flash.replaceChildren(band);
    flash.hidden = false;
    stage.classList.add("shock-shake");
    await pauseStoryMotion(1800);
  } finally {
    stage.classList.remove("shock-shake");
    flash.hidden = true;
  }
}

async function showStoryChronicleRecap(entries) {
  const recap = $("#chronicle-recap");
  const go = recap.querySelector(".go");
  const list = recap.querySelector(".list");
  list.innerHTML = `<ol class="chronicle">${chronicleRows(entries)}</ol>`;
  recap.hidden = false;
  list.scrollTop = 0;
  try {
    go.focus({ preventScroll: true });
    await inTalk(() => untilSkipped((done) => {
      go.onclick = done;
      return () => { go.onclick = null; };
    }));
  } finally {
    recap.hidden = true;
  }
}

async function storyAct(action) {
  if (storyBusy || action.version !== state.version) return;
  storyBusy = true;
  mode = "scene";
  stopCycle();
  const before = state;
  try {
    const res = await requestStoryAction(action);
    if (res.penalty_ms > 0) {
      await pauseClock();
      await showPenaltyFeedback(res.penalty_ms);
    } else if (res.penalty_ms === 0 && ["backed", "lack", "wrong_card", "wrong_followup"].includes(res.result)) {
      await pauseClock();
      playSfx("bad");
    } else if (res.result === "combo_shift" ||
               (state.step === "choosing" && state.selected_word !== null && !state.followup &&
                ["break", "agree", "advanced"].includes(res.result))) {
      await pauseClock();
      if (res.result === "combo_shift" && typeof music !== "undefined") music.pause();
      if (!state.finished) await showEvidenceSplash();
    } else if (action.type === "pick" && ["correct", "zero_break", "zero_agree", "agree_correct"].includes(res.result)) {
      if (typeof music !== "undefined") music.pause();
      clearStage();
      if (state.step === "choosing") {
        await pauseClock();
        if (state.finished) return finish();
      }
      const choice = before.choices.find((c) => c.word === action.word);
      const statement = storyStatement(choice.speaker || before.debate_speaker, choice);
      const agree = res.result === "zero_agree" || res.result === "agree_correct";
      await shatterKeyword(`story:${before.debate_index}`, statement, action.word, agree);
    } else if (res.result === "correct" && action.type === "followup" && typeof music !== "undefined") {
      music.pause();
    }
  } catch (error) {
    console.error(error);
  } finally {
    storyBusy = false;
  }
  if (before.debate_index !== state.debate_index) {
    storyWordIndex = 0;
    storyCycleCount = 0;
  }
  await renderStory();
}

async function requestStoryAction(action) {
  const res = await api("/api/act", { version: state.version, ...action });
  if (res.state) accept(res.state);
  if (res.error) console.error(res.error);
  return res;
}

async function advanceStory(action = { type: "next" }) {
  const res = await requestStoryAction(action);
  if (res.error) throw new Error(res.error);
}

async function playStoryOpening() {
  clearStoryRoom();
  storyIntertitleVersion = null;
  storyWordIndex = 0;
  storyCycleCount = 0;
  storyInvestigationSplashShown = false;
  storyTrialSplashShown = false;
  storyChronicleRecapShown = false;
  storyDiscoveryPhase = null;
  if (state.step === "table") await advanceStory({ type: "begin_story" });
  const from = state.table_setting.steps.findIndex((step) => step.kind === state.step);
  if (from < 0) throw new Error(`unknown story table step ${state.step}`);
  await playOpening(state, {
    from,
    playStep: async (step, box) => {
      if (step.kind === "scenario" && state.line_run.length) {
        do {
          await advanceStory(await playStoryScene());
        } while (state.step === "scenario");
      } else {
        await playOpeningLines(step, box);
        if (step.kind !== "start") await advanceStory();
      }
    },
  });
  clearDiscoveryTint();
  await advanceStory();
  if (state.phase === "scene" && typeof reachedPick === "function") reachedPick();
}

function showStoryCue(scene, cardId) {
  const cue = $("#line-cue");
  const entry = cardId && (scene.card_cues?.[cardId] || scene.evidence.find((e) => e.id === cardId));
  cue.hidden = !entry;
  cue.replaceChildren();
  if (!entry) return;
  const picture = entry.map_pin && !entry.image
    ? evidenceMap(scene.board, entry.map_pin)
    : `<span class="cue-art">${entryArt(scene, entry)}</span>`;
  cue.innerHTML = `${picture}<b>${esc(entry.name)}</b>`;
}

const storyThought = (line) => isInner(line) || /^\([\s\S]*\)$|^（[\s\S]*）$/.test(line.text.trim());

function storyLinePresenter(scene, { atTable = false } = {}) {
  const slots = [null, null];
  let active = -1;
  function remember(line) {
    if (!line.speaker || line.speaker === "narrator" || storyThought(line)) {
      slots.fill(null);
      active = -1;
      return false;
    }
    const speaker = personId(line.speaker);
    if (!Object.hasOwn(scene.cast, speaker)) return false;
    const at = slots.indexOf(speaker);
    active = at < 0 ? (active === 0 ? 1 : 0) : at;
    slots[active] = speaker;
    return slots.every(Boolean);
  }

  if (!atTable && scene.line_index > 0) {
    for (const line of scene.log.slice(-scene.line_index - 1, -1)) remember(line);
  }
  return async (line) => {
    if (line.effect === "discovery") await playDiscoveryBeat(line.effect_label);
    if (skipping) return;
    showStoryCue(scene, line.card);
    const dual = !atTable && remember(line);
    const el = $("#portrait");
    el.classList.toggle("dual", dual);
    if (!dual) return showPortrait(line.speaker, isInner(line) || line.speaker === "narrator");
    el.classList.remove("dim");
    el.replaceChildren(...slots.map((speaker, at) => {
      const stand = document.createElement("div");
      stand.className = at === active ? "stand speaking" : "stand listening";
      stand.append(face(speaker));
      return stand;
    }));
    highlightSpeaker(slots[active]);
  };
}

async function playStoryRun({ version, phase, line_run }, present) {
  // Story lines had individual taps even when their text looked like an old-case relay.
  const inRoom = present && phase === "scene";
  const lines = inRoom
    ? line_run.map((line) => storyThought(line) ? { ...line, inner: true } : line)
    : line_run;
  await playLines(lines, { relay: false, present, holdLast: Boolean(inRoom) });
  return { type: "advance_lines", version, count: line_run.length };
}

async function playStoryScene() {
  const sceneState = state;
  const { version, phase, step, scene_index: scene } = sceneState;
  const stage = $("#stage");
  if (phase !== "scene" || step === "scenario" || stage.classList.contains("at-table")) {
    try {
      return await playStoryRun(sceneState, storyLinePresenter(sceneState, { atTable: true }));
    } finally {
      showStoryCue();
    }
  }
  const intertitle = storyIntertitleVersion === version ? null : sceneState.intertitle;
  if (intertitle) storyIntertitleVersion = version;
  logScene(`story:scene:${scene}`, sceneState.scene_title);
  try {
    await enterStoryRoom(sceneState, intertitle, stage);
    layoutHud();
    return await playStoryRun(sceneState, storyLinePresenter(sceneState));
  } catch (error) {
    clearStoryRoom();
    throw error;
  }
}

async function playStoryPile(res, from) {
  if (res && res.result !== "scene") throw new Error("the pile did not open");
  mode = "scene";
  try {
    while (state.active_pile) {
      let action;
      if (state.step === "revealed") {
        clearStoryPresentation();
        await updateSceneBg(state.background);
        await drawEntries(state.new_evidence, from, [], { markNew: true });
      } else action = await playStoryScene();
      await advanceStory(action);
    }
  } finally {
    clearStoryRoom();
  }
}

async function renderStory() {
  if (state.finished) return finish();
  const { version, phase, step, debate_index: debate } = state;
  if (phase !== "scene") clearStoryRoom();
  const next = () => storyAct({ type: "next", version });
  mode = "scene";
  storyPanelTap = null;
  clearTimeout(cutSwap);
  clearStage();
  renderTrack();
  // Consecutive scenes can render in the same phase. Keep the discovery aftermath silent through them.
  if (storyDiscoveryPhase !== phase) {
    storyDiscoveryPhase = null;
    playScene(resolveMusicScene(state.music_scene || (phase === "debate" ? "trial" : "default")));
  }
  if (phase === "investigation" || state.active_pile) {
    showPortrait(null);
    if (phase === "investigation" && !storyInvestigationSplashShown) {
      storyInvestigationSplashShown = true;
      await splash("수사 개시");
      if (state.finished) return finish();
      if (state.version !== version) return;
    }
    logScene(`investigation:${debate}`, "수사");
    await investigate({ act: requestStoryAction, playPile: playStoryPile, autoBegin: true });
    return renderStory();
  }
  if (phase === "scene") return storyAct(await playStoryScene());
  if (phase === "debate" && debate === 0) {
    if (!storyChronicleRecapShown && Array.isArray(state.chronicle) && state.chronicle.length && !skipping) {
      storyChronicleRecapShown = true;
      await pauseClock();
      if (state.finished) return finish();
      if (state.version !== version) return;
      await showStoryChronicleRecap(state.chronicle);
      if (state.finished) return finish();
      if (state.version !== version) return;
    }
    const startsTrial = step === "trial_opening" ||
      (storyChronicleRecapShown && (step === "bridge" || step === "opening"));
    if (!storyTrialSplashShown && startsTrial) {
      storyTrialSplashShown = true;
      await splash("재판 개시");
      if (state.finished) return finish();
      if (state.version !== version) return;
    }
  }
  if (step === "choosing") {
    await resumeClock();
    if (state.finished) return finish();
    if (state.version !== version) return;
    reachedPick();
    mode = "trial";
    chooseStory(version);
    return;
  }
  logScene(`story:debate:${debate}`, BEAT_KIND.debate);
  if (step === "opening") {
    await splash(BEAT_SPLASH.debate);
    return next();
  }
  return storyAct(await playStoryRun(state));
}

function chooseStory(version) {
  const { choices, selected_word: selected, selected_mode: selectedMode, combo_card: comboCard, followup } = state;
  const pick = (word, card, pickMode) => ({ type: "pick", version, word, card, ...(pickMode && { mode: pickMode }) });
  if (followup) {
    showPortrait(null);
    renderChoices(
      followup.options.map((opt) => ({
        title: opt.label,
        index: opt.index,
        person: Boolean(opt.person),
        key: opt.person || undefined,
      })),
      (opt) => confirmAction("추궁", opt.title, { type: "followup", version, option: opt.index }),
      { head: followup.prompt },
    );
    return;
  }
  if (selected !== null) {
    showPortrait(null);
    const cards = comboCard ? state.evidence.filter((entry) => entry.name !== comboCard) : state.evidence;
    renderChoices(cards.map((entry) => ({ title: entry.name, entry })),
      (card, button) => confirmAction("제시", card.title,
        pick(selected, card.entry.card_key ?? card.title, selectedMode === "agree" ? selectedMode : undefined),
        button, card.entry),
      { cards: true });
    return;
  }
  const statements = choices.map((choice) => storyStatement(choice.speaker || state.debate_speaker, choice));
  const logKey = `story:${state.debate_index}`;
  const isCurrent = () => !storyBusy && state.version === version;
  const isShowing = (next) => isCurrent() && mode === "trial" && storyPanelTap === next;
  const select = (index) => {
    if (mode === "trial") show(index);
  };

  async function startStoryLap() {
    stopCycle();
    storyPanelTap = null;
    $("#panel").hidden = true;
    mode = "scene";
    await pauseClock();
    if (state.finished) return finish();
    if (state.version !== version) return;
    await splash(BEAT_SPLASH.debate);
    if (state.finished) return finish();
    if (state.version !== version) return;
    await resumeClock();
    if (state.finished) return finish();
    if (state.version !== version) return;
    show(0);
  }

  function showLoopLine() {
    const lines = state.loop_lines || [];
    if (!lines.length) return startStoryLap();
    const at = Math.min(storyCycleCount, lines.length - 1);
    const line = lines[at];
    const next = () => {
      if (isShowing(next)) return startStoryLap();
    };
    logLine(line, { once: `${logKey}:loop:${at}` });
    storyCycleCount += 1;
    storyPanelTap = next;
    sayLine(line);
    renderPager(statements, { active: -1, select, next });
    schedule(readMs(plainText(line.text), 2500, 120, 5000, 9000), next);
  }

  function showReaction(index, at) {
    const line = choices[index].reactions?.[at];
    if (!line) return index + 1 < statements.length ? show(index + 1) : showLoopLine();
    const advanceReaction = () => {
      if (isShowing(advanceReaction)) return showReaction(index, at + 1);
    };
    logLine(line, { once: `${logKey}:${statements[index].id}:reaction:${at}` });
    storyPanelTap = advanceReaction;
    sayLine(line);
    renderPager(statements, { active: index, select, next: advanceReaction });
    schedule(readMs(plainText(line.text), 2200, 110, 3500, 8000), advanceReaction);
  }

  function show(index) {
    if (!isCurrent()) return;
    mode = "trial";
    storyWordIndex = index;
    const next = () => {
      if (isShowing(next)) return showReaction(index, 0);
    };
    storyPanelTap = next;
    const statement = statements[index];
    logLine(statement, { once: `${logKey}:${statement.id}` });
    drawStatement(statement, (seg) => {
      if (!isShowing(next)) return;
      mode = "scene";
      storyPanelTap = null;
      const { agree, counter } = choices[index];
      const dual = agree != null;
      const retort = { label: counter.replace(/\.+$/, "") };
      const options = dual ? [
        { mode: "agree", label: agree.replace(/\.+$/, "") }, { ...retort, mode: "refute" },
      ] : [retort];
      showChips({ statement, seg, hold: () => holdRenderedStatement(seg.fact),
        kind: dual ? "dual" : "retort", options,
        onBack: () => leaveRetort({ close: null, resume: () => show(index) }),
        onPick: (opt) => storyAct(pick(seg.fact, null, opt.mode)) });
    });
    renderPager(statements, { active: index, select, next });
    schedule(readMs(plainText(choices[index].text), 3000, 150, 6000, 12000), next);
  }
  show(storyWordIndex);
}
