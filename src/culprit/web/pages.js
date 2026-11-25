// Pages instead of scrolling. A game screen is a fixed stage: nothing on it scrolls. A list longer than
// its box is cut into pages of whole rows and shown one page at a time, with a bar under it (.pages): a
// dot arrow each way and one dot per page, the current one lit. The bar shows only when there is more
// than one page. A finger can also swipe the list sideways; keys.js turns pages with the arrow keys.
//
// pageList(list) lays the list's children out once they are in: it shows them all, and if they run past
// the list's box it groups them into rows (children sharing a top) and fills each page with as many rows
// as fit. The list must be squeezable (a flex child with min-height 0, or a box of fixed size) inside a
// `room`: the box the screen sizes, which the list's size follows (default the list's parent). A child
// marked data-keep (a heading) is never left at the foot of a page without what follows it. The layout
// is made again whenever the room changes size.
//   start  the child whose page is shown first, or a page number (default the first page)
//   hold   keep every page as tall as the first (default), so a box centred on the screen and its page
//          turner do not jump as pages turn
const pagers = new Map(); // list -> { bar, room, hold, size, pages, at }

function pagerBar(list) {
  const bar = document.createElement("div");
  bar.className = "pages";
  bar.hidden = true;
  bar.innerHTML = `<button class="px turn" data-by="-1" aria-label="이전 쪽">${sprite("left")}</button>` +
    `<span class="dots"></span><button class="px turn" data-by="1" aria-label="다음 쪽">${sprite("right")}</button>`;
  // The bar sits on screens that move on with a tap anywhere (the proof sheet, the opening's table), so
  // its own taps stop here.
  bar.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const turn = ev.target.closest(".turn");
    if (turn) turnPage(list, Number(turn.dataset.by));
  });
  list.after(bar);
  return bar;
}

function pageList(list, { start = 0, room = list.parentElement, hold = true } = {}) {
  forgetGone();
  let p = pagers.get(list);
  if (!p || !p.bar.isConnected) {
    p = { bar: pagerBar(list), room, hold, size: "", pages: [], at: 0 };
    pagers.set(list, p);
    // Rows are told apart by their items' tops, measured from the list itself.
    if (getComputedStyle(list).position === "static") list.style.position = "relative";
    roomWatch.observe(room);
    swipeTurns(list);
  }
  layoutPages(list, start);
}

function layoutPages(list, start) {
  const p = pagers.get(list);
  // Text decides the rows' heights, so a layout made before the dot font is in is made again after.
  if (document.fonts.status !== "loaded") {
    document.fonts.ready.then(() => { if (list.isConnected) layoutPages(list, p.pages[p.at] ? p.pages[p.at][0] : start); });
  }
  const items = [...list.children];
  items.forEach((el) => { el.hidden = false; });
  list.style.height = "";
  p.bar.hidden = true;
  p.size = sizeOf(p.room);
  if (!items.length || list.scrollHeight <= list.clientHeight + 1) {
    p.pages = [items];
    return showPage(list, 0);
  }
  p.bar.hidden = false;
  const style = getComputedStyle(list);
  const room = list.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
  if (p.hold) list.style.height = `${list.offsetHeight}px`;
  const rows = [];
  for (const el of items) {
    const top = el.offsetTop, bottom = top + el.offsetHeight, row = rows[rows.length - 1];
    if (row && Math.abs(row.top - top) < 2) { row.items.push(el); row.bottom = Math.max(row.bottom, bottom); }
    else rows.push({ top, bottom, items: [el] });
  }
  const pages = [];
  let page = null;
  for (const row of rows) {
    if (page && row.bottom - page[0].top > room) {
      // A heading at the foot of a page goes over with what it heads.
      const kept = [];
      while (page.length > 1 && page[page.length - 1].items.every((el) => el.hasAttribute("data-keep"))) kept.unshift(page.pop());
      pages.push(page);
      page = kept;
    }
    if (!page || !page.length) page = [];
    page.push(row);
  }
  pages.push(page);
  p.pages = pages.map((rowsOf) => rowsOf.flatMap((row) => row.items));
  const at = typeof start === "number" ? start : p.pages.findIndex((items) => items.includes(start));
  showPage(list, Math.min(Math.max(at, 0), p.pages.length - 1));
}

function showPage(list, at) {
  const p = pagers.get(list);
  p.at = at;
  p.pages.forEach((items, i) => items.forEach((el) => { el.hidden = i !== at; }));
  p.bar.querySelector(".dots").innerHTML = p.pages.map((_, i) => `<i class="${i === at ? "on" : ""}"></i>`).join("");
  const [prev, next] = p.bar.querySelectorAll(".turn");
  prev.disabled = at === 0;
  next.disabled = at === p.pages.length - 1;
}

// Turns the list `by` pages; false when there is no page that way.
function turnPage(list, by) {
  const p = pagers.get(list);
  if (!p || p.bar.hidden) return false;
  const at = p.at + by;
  if (at < 0 || at >= p.pages.length) return false;
  showPage(list, at);
  return true;
}

function canTurn(list, by) {
  const p = pagers.get(list);
  return !!p && !p.bar.hidden && p.at + by >= 0 && p.at + by < p.pages.length;
}

function pageAt(list) {
  const p = pagers.get(list);
  return p ? p.at : 0;
}

// The paged list an element belongs to (one of its items, or its bar's arrows), if it has pages.
function pagedListOf(el) {
  for (const [list, p] of pagers) {
    if (!list.isConnected || p.bar.hidden) continue;
    if (list.contains(el) || p.bar.contains(el)) return list;
  }
  return null;
}

// The paged list shown inside `root`, if any.
function pagedListIn(root) {
  for (const [list, p] of pagers) {
    if (list.isConnected && !p.bar.hidden && root.contains(list) && list.offsetParent !== null) return list;
  }
  return null;
}

// Screens redraw their lists (the notebook on every tap): the lists gone from the page are let go.
function forgetGone() {
  for (const [list, p] of pagers) {
    if (list.isConnected) continue;
    pagers.delete(list);
    if (![...pagers.values()].some((other) => other.room === p.room)) roomWatch.unobserve(p.room);
  }
}

function sizeOf(room) {
  return `${room.clientWidth}x${room.clientHeight}`;
}

// The room changes with the window and with the HUD above a list; the layout is then made again, on
// the page that holds the first item shown.
const roomWatch = new ResizeObserver(() => {
  forgetGone();
  for (const [list, p] of pagers) {
    if (list.offsetParent === null || sizeOf(p.room) === p.size) continue;
    layoutPages(list, p.pages[p.at] ? p.pages[p.at][0] : 0);
  }
});

// A sideways swipe on a list turns its page. The browser keeps vertical panning (there is none to do,
// but a page can still be zoomed), and a swipe that ends on an item does not also press it.
const SWIPE_PX = 40;

function swipeTurns(list) {
  let from = null;
  list.style.touchAction = "pan-y pinch-zoom";
  list.addEventListener("pointerdown", (ev) => { from = ev.pointerType === "mouse" ? null : [ev.clientX, ev.clientY]; });
  list.addEventListener("pointerup", (ev) => {
    if (!from) return;
    const dx = ev.clientX - from[0], dy = ev.clientY - from[1];
    from = null;
    if (Math.abs(dx) < SWIPE_PX || Math.abs(dx) < Math.abs(dy) * 1.5) return;
    if (!turnPage(list, dx < 0 ? 1 : -1)) return;
    const eat = (c) => { c.stopPropagation(); c.preventDefault(); };
    addEventListener("click", eat, { capture: true, once: true });
    setTimeout(() => removeEventListener("click", eat, { capture: true }), 300); // a swipe off any item clicks nothing
  });
}
