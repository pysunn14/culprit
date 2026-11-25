const libraryPanel = document.getElementById("library");
const libraryCases = libraryPanel.querySelector(".library-cases");
const libraryFile = libraryPanel.querySelector('input[type="file"]');
let libraryBusy = false;

function libraryFeedback(text = "", error = false) {
  const banner = libraryPanel.querySelector(".library-feedback");
  banner.textContent = text;
  banner.classList.toggle("red", error);
  banner.hidden = !text;
}

function libraryError(error) {
  const message = error.message;
  if (message.includes("is locked")) return "이전 챕터를 해결하면 열립니다";
  if (message.includes("story speakers outside the pack"))
    return `팩에 없는 화자가 있습니다. ${message.split(": ")[1]}`;
  return `처리하지 못했어요. ${message.split("\n").slice(0, 3).join(" ").slice(0, 180)}`;
}

async function libraryOperation(run) {
  if (libraryBusy) return;
  libraryBusy = true;
  libraryPanel.setAttribute("aria-busy", "true");
  try {
    await run();
  } catch (error) {
    libraryFeedback(libraryError(error), true);
  } finally {
    libraryBusy = false;
    libraryPanel.removeAttribute("aria-busy");
  }
}

async function libraryRequest(path = "", body) {
  let result;
  try {
    result = await api(`/api/library${path}`, body);
  } catch {
    throw new Error("서버 응답을 읽을 수 없습니다. 다시 시도해 주세요.");
  }
  if (result.error) throw new Error(result.error);
  return result;
}

async function openLibrary(kind) {
  mode = "start";
  $("#stage").classList.add("titled");
  $("#title").hidden = $("#overlay").hidden = true;
  const heading = $("#library-heading");
  heading.textContent = kind === "chapter" ? "공식 챕터" : "커스텀 스토리";
  libraryPanel.dataset.kind = kind;
  libraryPanel.querySelector(".library-import").hidden = kind !== "custom";
  libraryCases.replaceChildren();
  libraryPanel.hidden = false;
  libraryPanel.scrollTop = 0;
  heading.focus();
  libraryFeedback("사건 목록을 불러오는 중…");
  await libraryOperation(async () => {
    renderLibrary(await libraryRequest());
    libraryFeedback();
  });
}

function elapsedLabel(ms) {
  const seconds = Math.floor(ms / 1000);
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}분 ${String(seconds % 60).padStart(2, "0")}초`;
}

function libraryEmblem(entry, fallback) {
  const art = entry.scenario_art;
  return `<span class="library-emblem" aria-hidden="true">${art
    ? pixImg(esc(`/scenarios/${encodeURIComponent(art)}`), 32)
    : sprite(fallback)}</span>`;
}

function chapterCard(entry) {
  const copy = `<span class="library-copy"><span class="library-number">${entry.number}장</span>
    <span class="library-title">${esc(entry.title)}</span>
    ${entry.subtitle ? `<span class="library-subtitle">${esc(entry.subtitle)}</span>` : ""}</span>`;
  const art = libraryEmblem(entry, "card");
  if (!entry.unlocked) return `<li class="px library-chapter locked">${art}${copy}
    <span class="library-locked">${sprite("lock")}이전 챕터를 해결하면 열립니다</span></li>`;

  const stamp = entry.cleared ? `<span class="library-clear"><span class="px red tag">해결 완료</span>
    <span>${elapsedLabel(entry.best_elapsed_ms)}</span></span>` : "";
  return `<li><button type="button" class="px library-chapter" data-library-action="play" data-id="${esc(entry.id)}">
    ${art}${copy}${stamp}<span class="library-start">시작하기 ${sprite("right")}</span></button></li>`;
}

function customCard(entry) {
  const ident = esc(entry.id);
  return `<li class="px library-custom" data-id="${ident}">${libraryEmblem(entry, "quote")}
    <span class="library-title">${esc(entry.title)}</span>
    <span class="library-controls">
      <button type="button" class="px gold" data-library-action="play" data-id="${ident}">플레이</button>
      <button type="button" class="px" data-library-action="confirm" data-id="${ident}">삭제</button>
    </span>
    <span class="library-confirm" hidden>이 사건을 삭제할까요?
      <button type="button" class="px red" data-library-action="delete" data-id="${ident}">삭제하기</button>
      <button type="button" class="px" data-library-action="cancel">취소</button>
    </span></li>`;
}

function renderLibrary(data) {
  const chapters = libraryPanel.dataset.kind === "chapter";
  const entries = chapters ? data.chapters : data.custom;
  libraryCases.innerHTML = entries.length ? entries.map(chapters ? chapterCard : customCard).join("") :
    `<li class="px library-empty">${sprite("quote")}불러온 커스텀 사건이 아직 없어요.</li>`;
}

libraryPanel.querySelector(".library-back").onclick = () => libraryOperation(async () => {
  const next = await api("/api/state");
  if (next.error) throw new Error(next.error);
  accept(next);
  libraryPanel.hidden = true;
  showStart();
  libraryFeedback();
});

libraryPanel.querySelector(".library-import").onclick = () => {
  if (!libraryBusy) libraryFile.click();
};

libraryFile.onchange = () => {
  const file = libraryFile.files[0];
  libraryFile.value = "";
  if (!file) return;
  libraryOperation(async () => {
    let payload;
    try {
      payload = JSON.parse(await file.text());
    } catch {
      libraryFeedback("사건 파일을 읽을 수 없어요. 올바른 JSON 파일을 선택해 주세요.", true);
      return;
    }
    const { entry, library } = await libraryRequest("/custom/import", { case: payload });
    renderLibrary(library);
    libraryFeedback(`‘${entry.title}’ 사건을 불러왔어요.`);
  });
};

libraryCases.onclick = (event) => {
  const button = event.target.closest("button[data-library-action]");
  if (!button || libraryBusy) return;
  const id = button.dataset.id;
  const action = button.dataset.libraryAction;
  if (action === "confirm" || action === "cancel") {
    const row = button.closest(".library-custom");
    const confirm = action === "confirm";
    row.querySelector(".library-confirm").hidden = !confirm;
    row.querySelector(".library-controls").hidden = confirm;
    row.querySelector(confirm ? '[data-library-action="delete"]' : '[data-library-action="confirm"]').focus();
  } else if (action === "delete") {
    libraryOperation(async () => {
      const { library } = await libraryRequest("/custom/delete", { id });
      renderLibrary(library);
      libraryFeedback("사건을 삭제했어요.");
      libraryPanel.querySelector(".library-import").focus();
    });
  } else if (action === "play") {
    if (typeof unlockMusic === "function") unlockMusic();
    libraryOperation(async () => {
      try {
        const { state: selected } = await libraryRequest("/select", { kind: libraryPanel.dataset.kind, id });
        libraryPanel.hidden = true;
        beginTrial(false, selected);
      } catch (error) {
        if (typeof music !== "undefined") music.pause();
        throw error;
      }
    });
  }
};
