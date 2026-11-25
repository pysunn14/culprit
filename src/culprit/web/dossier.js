// The investigation notebook (수사 수첩): the entry book (도감), the timetable and the board map with who was where
// (whereabouts.js), the cast with each person's profile, and the settled questions. Everything is drawn
// from the latest /api/state.
// Entries come in four kinds; a person entry shows that person's face and a place entry its room's
// name, so the player can tell at a glance what an entry is about.
const ENTRY_KINDS = ["item", "place", "person", "record"];
const KIND_LABEL = { item: "물건", place: "현장", person: "인물", record: "기록" };
const ROLE_LABEL = { suspect: "용의자", victim: "피해자" };

let dossierTab = "evidence";
let evidencePick = null; // the entry whose details are open
let evidenceReading = false; // held upright, that entry's card is open on its own (renderReader)
let castPick = null; // the person whose profile is open

function roomName(id) {
  return state.board.rooms.find((r) => r.id === id).name;
}

// An entry's icon: an item's art redrawn n dots square, a person's face as big, and a door or a
// written sheet for the kinds that have no art.
function entryIcon(e, n) {
  if (e.kind === "person") return faceToken(e.subject, n);
  if (e.kind === "place") return sprite("door");
  if (e.kind === "record") return sprite("quote");
  return e.image ? pixImg(e.image, n) : sprite("box");
}

// What the entry is about: the person or the room.
function entrySubject(e) {
  if (!e.subject) return "";
  if (e.kind === "person") return person(e.subject).name;
  if (e.kind === "place") return roomName(e.subject);
  return "";
}

function kindTag(e) {
  const about = entrySubject(e);
  return `<span class="px tag kind k-${e.kind}">${KIND_LABEL[e.kind]}</span>` + (about ? `<span class="about">${esc(about)}</span>` : "");
}

function dossierEntryCard(entry) {
  const options = entry.map_pin && !entry.image ? { art: evidenceMap(state.board, entry.map_pin) } : undefined;
  return entryCard(state, entry, null, options);
}

// The entry book: the entries as slots, grouped by kind under a heading each and turned in pages. Held sideways
// the picked entry stands beside them as its card, sized to its share of the pane (cards.js fitCards). Held
// upright there is no room for a card under the slots (a long card on a small phone needs nearly all of the
// pane), so a slot opens its card on its own (renderReader), as a person's profile opens.
function renderEntries(pane) {
  const story = state.format === "story";
  const groups = story
    ? (state.evidence.length ? [["evidence", state.evidence]] : [])
    : ENTRY_KINDS.map((kind) => [kind, state.evidence.filter((e) => e.kind === kind)]).filter(([, list]) => list.length);
  const ordered = groups.flatMap(([, list]) => list);
  if (!ordered.length) { pane.innerHTML = `<p class="empty">없음</p>`; return; }
  const picked = ordered.find((e) => e.id === evidencePick) || ordered[0];
  const upright = matchMedia("(orientation: portrait)").matches;
  if (!upright && picked) markEntryRead(picked.id);
  if (upright && evidenceReading) return renderReader(pane, ordered, picked);
  pane.innerHTML = `<div class="book"><div class="shelf"><div class="list inventory">` + groups.map(([kind, list]) => {
    const label = kind === "evidence" ? "증거" : KIND_LABEL[kind];
    const tagClass = kind === "evidence" ? "item" : kind;
    return `<h4 class="kind-head" data-keep><span class="px tag kind k-${tagClass}">${label}</span><b>${list.length}</b></h4>` + list.map((e) =>
      `<button class="px slot k-${story ? "item" : e.kind}${e === picked ? " on" : ""}${isUnread(e.id) ? " unread" : ""}" data-id="${e.id}" aria-label="${esc(e.name)}">` +
      `<span class="art">${entryIcon(e, 32)}</span><span class="cap">${esc(!story && e.kind === "place" && e.subject ? roomName(e.subject) : e.name)}</span></button>`)
      .join("");
  }).join("") + `</div></div>` + (upright ? "" : `<div class="detail">${dossierEntryCard(picked)}</div>`) + `</div>`;
  if (!upright) {
    const book = pane.querySelector(".book"), detail = pane.querySelector(".detail");
    if (!fitCards(detail, detail, { w: book.clientWidth * DETAIL_SHARE, h: book.clientHeight })) console.warn(unfit(picked));
  }
  const shelf = pane.querySelector(".list");
  pageList(shelf, { start: shelf.querySelector(".slot.on") });
  pane.querySelectorAll(".slot").forEach((b) => {
    b.onclick = () => { evidencePick = b.dataset.id; markEntryRead(evidencePick); evidenceReading = upright; renderDossier(); };
  });
}
// The most of the book's width the picked card takes held sideways (a short screen's wide card needs a little
// over half).
const DETAIL_SHARE = 0.55;

const unfit = (e) => `the card of ${e.id} does not fit the notebook even at its smallest`;

// A picked entry on its own: the way back to the slots, a turn to the entry before and after it, and its card as
// big as the rest of the pane holds.
function renderReader(pane, ordered, picked) {
  markEntryRead(picked.id);
  const at = ordered.indexOf(picked);
  pane.innerHTML = `<div class="reader"><div class="bar"><button class="px red back">${sprite("left")}<span>돌아가기</span></button>` +
    `<div class="turns"><button class="px turn" data-by="-1" aria-label="앞 항목">${sprite("left")}</button>` +
    `<button class="px turn" data-by="1" aria-label="다음 항목">${sprite("right")}</button></div></div>` +
    `<div class="detail">${dossierEntryCard(picked)}</div></div>`;
  const detail = pane.querySelector(".detail");
  if (!fitCards(detail, detail, { w: pane.querySelector(".reader").clientWidth, h: detail.clientHeight })) console.warn(unfit(picked));
  pane.querySelector(".back").onclick = () => { evidenceReading = false; renderDossier(); };
  pane.querySelectorAll(".turn").forEach((b) => {
    const next = ordered[at + Number(b.dataset.by)];
    b.disabled = !next;
    b.onclick = () => { evidencePick = next.id; renderDossier(); };
  });
}

// The people at the table; tapping one opens their profile.
function renderCast(pane, page) {
  pane.innerHTML = `<div class="list people">` + Object.keys(state.cast).map((id) =>
    `<button class="px person" data-id="${id}"><span class="px chip" style="--c:${personColor(id)}">${faceToken(id, 24)}</span>` +
    `<b>${esc(state.cast[id].name)}</b><span>${ROLE_LABEL[state.cast[id].role]}</span></button>`).join("") + `</div>`;
  pageList(pane.querySelector(".list"), { start: page });
  pane.querySelectorAll(".person").forEach((b) => {
    b.onclick = () => { castPick = b.dataset.id; renderDossier(); };
  });
}

// A profile: the pack's original illustration, then the facts (name left, value right) and the bio.
// The illustration is shown whole and as drawn. Without one the picture is a pixel portrait whole and
// big, at whole pixels per dot, or an illustrated portrait's bust; a person without a profile shows
// only the name and the picture.
function profilePicture(p) {
  if (p.art) return `<img class="original" src="${p.art}" alt="${esc(p.name)}">`;
  if (p.portrait && p.portrait_style === "pixel") return `<img class="original pixel" src="${p.portrait}" alt="${esc(p.name)}">`;
  return portraitBox(p, "bust", [70, 48]);
}

// The sheet is turned in pages when it runs longer than its share of the pane: the name, a row per
// fact and the bio a sentence at a time, so a page never ends inside a line.
function renderProfile(pane, id, page) {
  const p = state.cast[id];
  const pic = profilePicture(p);
  const facts = p.profile.facts.map((f) => `<div class="fact"><b>${esc(f.label)}</b><span>${esc(f.value)}</span></div>`).join("");
  const bio = (p.profile.bio || "").split(/(?<=[.!?])\s+/).filter(Boolean)
    .map((line, i) => `<p class="bio${i ? "" : " first"}">${esc(line)}</p>`).join("");
  pane.innerHTML = `<div class="profile"><button class="px red back"><span data-spr="left"></span><span>돌아가기</span></button>` +
    `<div class="px pic">${pic}</div><div class="px paper sheet"><div class="list"><h3>${esc(p.name)}</h3>${facts}${bio}</div></div></div>`;
  fillSprites(pane);
  pageList(pane.querySelector(".sheet .list"), { start: page, room: pane.querySelector(".profile") });
  pane.querySelector(".back").onclick = () => { castPick = null; renderDossier(); };
}

// Redrawn with the same tab and person in view (the screen changed size, an entry came in), the pane
// stays on the page it was on.
let shownView = null;

const CHRONICLE_SOURCE = { scene: "현장", card: "증거", debate: "논파" };

function chronicleRows(entries) {
  return entries.map(({ time, place, summary, source }) =>
    `<li class="chronicle-row"><div class="meta"><span class="px tag time">${esc(time ?? "시각 미상")}</span>` +
    (place ? `<span class="place">${esc(place)}</span>` : "") +
    `<span class="px tag source source-${esc(source)}">${CHRONICLE_SOURCE[source]}</span></div>` +
    `<p>${esc(summary)}</p></li>`).join("");
}

function renderChronicle(pane, page) {
  const entries = state.chronicle ?? [];
  if (!entries.length) {
    pane.innerHTML = '<p class="empty">아직 기록된 사건이 없습니다.</p>';
    return;
  }
  pane.innerHTML = `<ol class="list chronicle">${chronicleRows(entries)}</ol>`;
  pageList(pane.querySelector(".list"), { start: page });
}

function renderDossier() {
  const pane = $("#dossier .pane");
  const view = `${dossierTab}/${castPick}`;
  const list = pane.querySelector(".list");
  const page = view === shownView && list ? pageAt(list) : 0;
  const chronicle = state.format === "story" && !state.whereabouts?.slots?.length;
  shownView = view;
  $("#dossier").classList.toggle("wide", ["map", "times", "evidence"].includes(dossierTab) || (dossierTab === "cast" && castPick !== null));
  document.querySelectorAll("#dossier nav [data-tab]").forEach((b) => {
    b.classList.toggle("on", b.dataset.tab === dossierTab);
    if (b.dataset.tab === "evidence") b.textContent = state.format === "story" ? "증거" : "도감";
    if (b.dataset.tab === "times") b.textContent = chronicle ? "사건기록부" : "시간표";
  });
  if (dossierTab === "map") {
    renderMap(pane);
  } else if (dossierTab === "times") {
    if (chronicle) renderChronicle(pane, page);
    else renderTimes(pane, page);
  } else if (dossierTab === "evidence") {
    renderEntries(pane);
  } else if (dossierTab === "findings") {
    // The evening's events head the tab, as the scenario card gave them (cards.js timelineListHtml).
    const found = state.findings || [];
    const head = state.timeline.length ? [`<div class="entry">${timelineListHtml(state.timeline)}</div>`] : [];
    const entries = [...head, ...found.map((f) => `<div class="entry"><b>${esc(f.title)}</b><p>${esc(f.answer)}</p></div>`)];
    pane.innerHTML = entries.length ? `<div class="list">${entries.join("")}</div>` : `<p class="empty">없음</p>`;
    if (entries.length) pageList(pane.querySelector(".list"), { start: page });
  } else if (dossierTab === "cast") {
    if (castPick) renderProfile(pane, castPick, page);
    else renderCast(pane, page);
  } else {
    throw new Error(`unknown notebook tab ${dossierTab}`);
  }
}
// The pane is sized by the screen; when it changes size the tab is laid out again for it.
new ResizeObserver(() => { if (!$("#dossier").hidden) renderDossier(); }).observe($("#dossier .pane"));

function openDossier(tab) {
  if (tab) dossierTab = tab;
  layoutHud();
  $("#dossier").hidden = false;
  renderDossier();
  renderUnread();
}

function openPersonProfile(id) {
  if (!state || !state.cast || !state.cast[id]) return openDossier("cast");
  if (!$("#dossier").hidden && dossierTab === "cast" && castPick === id) return closeDossier();
  dossierTab = "cast";
  castPick = id;
  openDossier("cast");
}

function closeDossier() {
  $("#dossier").hidden = true;
}

// New entries fly into the notebook; unseen entry IDs light the red dot on the notebook and their slots.
function pulseEmblem(newIds = []) {
  const emblem = $("#emblem");
  emblem.classList.remove("got");
  void emblem.offsetWidth; // restart the animation when entries arrive back to back
  emblem.classList.add("got");
  if (Array.isArray(newIds) && newIds.length) markUnread(newIds);
  playSfx("note");
}

function wireDossier() {
  $("#emblem").onclick = () => {
    playSfx("open");
    if ($("#dossier").hidden) openDossier();
    else closeDossier();
  };
  $("#dossier .close").onclick = () => { playSfx("open"); closeDossier(); };
  document.querySelectorAll("#dossier nav [data-tab]").forEach((b) => {
    b.onclick = () => { playSfx("tick"); dossierTab = b.dataset.tab; castPick = null; evidenceReading = false; renderDossier(); };
  });
}
