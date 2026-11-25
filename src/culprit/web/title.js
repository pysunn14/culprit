let bootNoticeShown = false;
let bootNoticeTimer = null;

function showBootNotice(notices) {
  const el = document.getElementById("boot-notice");
  if (!el || bootNoticeShown || !Array.isArray(notices) || !notices.length) return;
  bootNoticeShown = true;
  const list = el.querySelector(".notice-list");
  list.replaceChildren(...notices.map((text) => {
    const li = document.createElement("li");
    li.textContent = text;
    return li;
  }));
  el.classList.remove("leaving");
  el.hidden = false;
  const openedAt = performance.now();
  let closing = false;
  const dismiss = (immediate = false) => {
    if (closing) return;
    if (!immediate && performance.now() - openedAt < 250) return;
    closing = true;
    clearTimeout(bootNoticeTimer);
    bootNoticeTimer = null;
    el.onclick = null;
    if (typeof reducedMotion === "function" && reducedMotion()) {
      el.hidden = true;
      return;
    }
    el.classList.add("leaving");
    setTimeout(() => { el.hidden = true; el.classList.remove("leaving"); }, 350);
  };
  el.onclick = () => dismiss(false);
  bootNoticeTimer = setTimeout(() => dismiss(true), 3600);
}

function renderTitle(state, { resume, start, library }) {
  const box = document.getElementById("title");
  drawTitleLayers(box, state.game_title, state.title_screen);
  if (state.title_screen) drawKeyArt(box.querySelector(".keyart"), state.title_screen);
  box.classList.remove("leaving");
  const [cont, fresh, chapters, custom] = box.querySelectorAll(".menu button");
  for (const button of [cont, fresh, chapters, custom]) button.classList.remove("picked");
  cont.hidden = !state.underway;
  cont.classList.toggle("px", Boolean(state.has_library));
  fresh.hidden = Boolean(state.has_library);
  chapters.hidden = custom.hidden = !state.has_library;
  cont.onclick = () => pickTitle(cont, resume);
  fresh.onclick = () => (state.underway ? askNewGame(fresh, start) : pickTitle(fresh, start));
  chapters.onclick = () => pickTitle(chapters, () => library("chapter"), { playMusic: false });
  custom.onclick = () => pickTitle(custom, () => library("custom"), { playMusic: false });
  box.querySelector(".ask").hidden = true;
  box.hidden = false;
  fitKeyArt();
  showBootNotice(state.title_screen?.notices);
}

function drawTitleLayers(box, title, screen) {
  const logo = box.querySelector(".logo");
  box.querySelector(".hero-art")?.remove();
  logo.classList.toggle("px", !screen?.logo);
  if (screen?.logo) {
    const image = new Image();
    image.className = "logo-art";
    image.alt = title;
    image.addEventListener("load", fitKeyArt, { once: true });
    image.src = screen.logo;
    logo.replaceChildren(image);
  } else {
    logo.innerHTML = '<span class="eyebrow">도트 추리 보드게임</span><span class="title-divider" aria-hidden="true"></span><span class="title-name"></span>';
    logo.querySelector(".title-name").textContent = title;
  }
  if (screen?.hero) {
    const hero = new Image();
    hero.className = "hero-art";
    hero.alt = "";
    box.querySelector(".menu").before(hero);
    hero.addEventListener("load", fitKeyArt, { once: true });
    hero.src = screen.hero;
  }
}

// Once an item is picked the menu takes no more taps. The music is let out inside the tap (browsers
// play sound only after one), then the title steps out and `then` takes over.
async function pickTitle(item, then, { playMusic = true } = {}) {
  for (const b of document.querySelectorAll("#title .menu button")) b.onclick = null;
  if (playMusic) unlockMusic();
  await leaveTitle(item);
  then();
}

function askNewGame(item, start) {
  const ask = document.querySelector("#title .ask");
  ask.hidden = false;
  ask.querySelector(".go").onclick = () => { ask.hidden = true; pickTitle(item, start); };
  ask.querySelector(".back").onclick = () => { ask.hidden = true; };
}

// The pack's key visual: a true low-resolution dot picture of a place of the game, with a cloud sprite
// drifting over it and window lights that dim now and then. Everything inside is placed in dots of the
// picture (--px, one dot), so the clouds and lights land on the picture's own grid. The picture is
// drawn once; until it has loaded the title keeps the board's outside pattern.
function drawKeyArt(art, screen) {
  const flicker = screen.flicker !== false;
  if (art.dataset.src === screen.art && art.dataset.flicker === String(flicker)) return;
  art.dataset.src = screen.art;
  art.dataset.flicker = String(flicker);
  const lights = (flicker ? screen.lights : []).map((light, i) =>
    `<div class="light" style="--i:${i}">` + light.panes.map((p) =>
      `<i style="left:calc(${p.x} * var(--px));top:calc(${p.y} * var(--px));width:calc(${p.width} * var(--px));` +
      `height:calc(${p.height} * var(--px));background:${light.dim}"></i>`).join("") + "</div>").join("");
  const clouds = screen.clouds.map((c) =>
    `<img class="cloud" src="${c.image}" alt="" data-x="${c.x}" data-seconds="${c.seconds}" ` +
    `style="left:calc(${c.x} * var(--px));top:calc(${c.y} * var(--px))">`).join("");
  art.innerHTML = `<img class="art" src="${screen.art}" alt="">${lights}${clouds}`;
  const pictures = [...art.querySelectorAll("img")];
  Promise.all(pictures.map((img) => img.decode())).then(() => {
    art.closest("#title").style.setProperty("--sky", topLeftColor(pictures[0]));
    art.hidden = false;
    fitKeyArt();
  });
}

// The color of a picture's top-left dot, which the sky above the picture takes.
function topLeftColor(img) {
  const ctx = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d");
  ctx.drawImage(img, 0, 0, 1, 1, 0, 0, 1, 1);
  const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
  return `rgb(${r} ${g} ${b})`;
}

// Scale the picture by a whole number of device pixels per dot, so every dot is the same square: the
// smallest such scale that covers the screen's width and at least KEYART_MIN_HEIGHT of its height. A
// wide picture made to cover a tall phone's whole height would show only a sliver of the house at huge
// dots; instead it stands on the bottom edge and its top row, the open sky, carries on up to the top
// (#title's background, --sky). Taller than the screen, it is cut evenly: sky above, garden below.
const KEYART_MIN_HEIGHT = 0.85;

function fitKeyArt() {
  const box = document.getElementById("title");
  if (!box.clientWidth || !box.clientHeight) return;
  const dpr = window.devicePixelRatio || 1;
  const [W, H] = [box.clientWidth * dpr, box.clientHeight * dpr];
  const art = box.querySelector(".keyart");
  const picture = art && !art.hidden ? art.querySelector(".art") : null;
  const [w, h] = [picture?.naturalWidth, picture?.naturalHeight];
  const s = w && h ? Math.max(Math.ceil(W / w), Math.ceil((H * KEYART_MIN_HEIGHT) / h)) : 0;

  const hero = box.querySelector(".hero-art");
  if (hero && hero.naturalWidth && hero.naturalHeight) {
    let maxH = Math.floor(H * (box.clientWidth <= 700 ? 0.46 : 0.58));
    const logoHeight = box.querySelector(".logo")?.offsetHeight;
    const menuHeight = box.querySelector(".menu")?.offsetHeight;
    if (logoHeight > 0 && menuHeight > 0) {
      const { paddingTop, paddingBottom } = getComputedStyle(box);
      const padding = parseFloat(paddingTop) + parseFloat(paddingBottom);
      const availableHeight = Math.max(0, box.clientHeight - padding - logoHeight - menuHeight - 12);
      if (availableHeight > 0) maxH = Math.floor(Math.min(H * 0.62, availableHeight * dpr));
    }
    const maxW = Math.floor(W * 0.9);
    const heroS = Math.max(1, Math.min(s || Infinity,
      Math.floor(maxH / hero.naturalHeight), Math.floor(maxW / hero.naturalWidth)));
    hero.style.width = `${(hero.naturalWidth * heroS) / dpr}px`;
    hero.style.height = `${(hero.naturalHeight * heroS) / dpr}px`;
  }

  if (!s) return;
  const left = Math.round((W - w * s) / 2);
  const top = h * s >= H ? Math.round((H - h * s) / 2) : H - h * s;
  art.style.cssText = `--px:${s / dpr}px;width:${(w * s) / dpr}px;height:${(h * s) / dpr}px;left:${left / dpr}px;top:${top / dpr}px`;
  // A cloud drifts right a whole dot at a time, leaves past the right edge and comes back from the left;
  // the negative delay starts it where the picture has it.
  for (const cloud of art.querySelectorAll(".cloud")) {
    const [x, cw, seconds] = [Number(cloud.dataset.x), cloud.naturalWidth, Number(cloud.dataset.seconds)];
    const span = w + cw;
    cloud.style.width = `calc(${cw} * var(--px))`;
    cloud.style.setProperty("--from", `calc(${-cw - x} * var(--px))`);
    cloud.style.setProperty("--to", `calc(${w - x} * var(--px))`);
    cloud.style.setProperty("--t", `${seconds}s`);
    cloud.style.setProperty("--n", span);
    cloud.style.setProperty("--d", `${(-seconds * (cw + x)) / span}s`);
  }
}
new ResizeObserver(fitKeyArt).observe(document.getElementById("title"));

// The picked item blinks and the screen steps out.
async function leaveTitle(item) {
  const box = document.getElementById("title");
  item.classList.add("picked");
  box.classList.add("leaving");
  const still = reducedMotion();
  await new Promise((resolve) => setTimeout(resolve, still ? 0 : 700));
  box.hidden = true;
}
