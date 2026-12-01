"use strict";

// Fence AR preview: a yard size, a fence type and height, then the fence in 3D and in AR, as one section (a panel between two posts) or
// the whole fence around the yard. The server builds the models from the iOS app's fence panels and posts
// (app/fence.py). On iPhone the USDZ carries every finish as a material variant, so AR Quick Look switches finishes
// from its own menu; Android's viewers have no such menu, so there each finish is a GLB of its own, chosen here.

// Yard sizes in feet: width along the front, depth front to back
const SIZES = [
  { w: 30, d: 30, name: "Small yard" },
  { w: 50, d: 50, name: "Medium yard" },
  { w: 70, d: 70, name: "Large yard" },
  { w: 50, d: 100, name: "Long lot" },
];
const TYPES = [
  { id: "wood", name: "Wood Privacy", img: "/static/fence/wood.png" },
  { id: "vinyl", name: "Vinyl Privacy", img: "/static/fence/vinyl.png" },
];
const HEIGHTS = [4, 5, 6, 8]; // mirrors app/fence.py HEIGHTS_FT

const state = { step: 1, size: null, type: "wood", height: 6, layout: "full", finish: null, fence: null };
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const quickLook = ArcsiteQuickLook.isSupported();
const isAndroid = /Android/i.test(navigator.userAgent);
// <model-viewer> shows the fence on the page everywhere, and runs AR on Android (WebXR, else Scene Viewer)
let viewerFailed = false; // without <model-viewer> the 3D view stays empty; AR links still work
import("/static/vendor/model-viewer.min.js").catch(() => {
  viewerFailed = true;
  busy.glb = false;
  if (state.step === 3) prepareAr();
});
if (isAndroid) {
  const v = $("#viewer");
  v.setAttribute("ar", "");
  v.setAttribute("ar-modes", "webxr scene-viewer");
  v.setAttribute("ar-scale", "fixed");
  v.setAttribute("ar-placement", "floor");
}

// ---------- navigation ----------

function go(step) {
  state.step = step;
  $$(".step").forEach((s) => (s.hidden = Number(s.dataset.step) !== step));
  $$("#progress li").forEach((li, i) => li.classList.toggle("on", i < step));
  ({ 2: renderFence, 3: renderPreview })[step]?.();
  window.scrollTo({ top: 0 });
}
$("#back").addEventListener("click", () => (state.step === 1 ? location.assign("/") : go(state.step - 1)));

const fmtFt = (ft) => `${Math.round(ft)}′`;

// ---------- step 1: yard size ----------

function planThumb({ w, d }) {
  // Every yard at one scale, so the sizes compare at a glance; posts every 6 ft or less as dots
  const box = 100, s = box / Math.max(...SIZES.flatMap((z) => [z.w, z.d])), W = w * s, D = d * s, x0 = (120 - W) / 2, y0 = (110 - D) / 2;
  const dots = [];
  for (const [len, horiz] of [[w, true], [d, false]]) {
    const n = Math.ceil(len / 6 - 1e-6);
    for (let i = 0; i <= n; i++) {
      const t = (i / n) * (horiz ? W : D);
      for (const edge of [0, 1]) {
        const [cx, cy] = horiz ? [x0 + t, y0 + edge * D] : [x0 + edge * W, y0 + t];
        dots.push(`<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="1.8"/>`);
      }
    }
  }
  return `<svg class="yard-icon" viewBox="0 0 120 110" aria-hidden="true">
    <rect class="y-yard" x="${x0}" y="${y0}" width="${W}" height="${D}"/>
    <rect class="y-fence" x="${x0}" y="${y0}" width="${W}" height="${D}"/>
    <g class="y-posts">${dots.join("")}</g></svg>`;
}

function renderSizes() {
  const box = $("#sizes");
  box.innerHTML = "";
  SIZES.forEach((size) => {
    const btn = document.createElement("button");
    btn.className = "card choice";
    btn.innerHTML = `<span class="shape-thumb">${planThumb(size)}</span>
      <span class="card-title">${fmtFt(size.w)} × ${fmtFt(size.d)}</span>
      <span class="card-sub">${size.name}<br>${2 * (size.w + size.d)} ft of fence</span>`;
    btn.addEventListener("click", () => {
      state.size = size;
      $$("#sizes .card").forEach((b) => b.classList.toggle("selected", b === btn));
      go(2);
    });
    box.appendChild(btn);
  });
}

// ---------- step 2: fence type and height ----------

function renderFence() {
  const types = $("#types");
  types.innerHTML = "";
  TYPES.forEach((t) => {
    const btn = document.createElement("button");
    btn.className = "card choice" + (t.id === state.type ? " selected" : "");
    btn.innerHTML = `<img class="type-img" src="${t.img}" alt=""><span class="card-title">${t.name}</span>`;
    btn.addEventListener("click", () => {
      if (state.type !== t.id) state.finish = null;
      state.type = t.id;
      renderFence();
    });
    types.appendChild(btn);
  });
  const heights = $("#heights");
  heights.innerHTML = "";
  HEIGHTS.forEach((h) => {
    const b = document.createElement("button");
    b.textContent = fmtFt(h);
    b.classList.toggle("selected", h === state.height);
    b.addEventListener("click", () => {
      state.height = h;
      renderFence();
    });
    heights.appendChild(b);
  });
}

async function loadFence(layout) {
  const res = await fetch("/api/fences", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type: state.type, layout, width_ft: state.size.w, depth_ft: state.size.d, height_ft: state.height }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : body.detail?.[0]?.msg || `Server returned ${res.status}`);
  }
  return res.json();
}

$("#to-preview").addEventListener("click", async () => {
  const btn = $("#to-preview");
  btn.disabled = true;
  btn.textContent = "Building the fence…";
  $("#gen-error").hidden = true;
  try {
    state.fence = await loadFence(state.layout);
    go(3);
  } catch (err) {
    $("#gen-error").textContent = `Could not build the fence. ${err.message}`;
    $("#gen-error").hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = "Continue";
  }
});

// ---------- step 3: preview and AR ----------

const currentFinish = () => state.fence.finishes.find((f) => f.id === state.finish) || state.fence.finishes[0];

function renderPreview() {
  const fence = state.fence;
  if (!fence.finishes.some((f) => f.id === state.finish)) state.finish = fence.finishes[0].id;
  $$("#layouts button").forEach((b) => b.classList.toggle("selected", b.dataset.layout === state.layout));

  const chips = $("#finishes");
  chips.innerHTML = "";
  fence.finishes.forEach((f) => {
    const b = document.createElement("button");
    b.className = "chip finish" + (f.id === state.finish ? " selected" : "");
    b.innerHTML = `<span class="swatch" style="background:${f.swatch}"></span><span>${f.title}</span>`;
    b.addEventListener("click", () => {
      state.finish = f.id;
      renderPreview();
    });
    chips.appendChild(b);
  });
  showModel();
  prepareAr();
}

// The server builds each model file the first time it is asked for, which takes a few seconds. Until the files the
// view and AR need are ready, the 3D view shows a spinner and AR Preview can't be tapped.
const busy = { fence: false, glb: false, ar: false };
const isBusy = () => busy.fence || busy.glb || busy.ar;
function updateBusy() {
  $("#viewer-busy").hidden = !isBusy();
  $("#ar-button").disabled = isBusy() || !(quickLook || isAndroid);
}
function showError(message) {
  $("#preview-error").textContent = message;
  $("#preview-error").hidden = !message;
}

function showModel() {
  const viewer = $("#viewer");
  const src = new URL(currentFinish().glb_url, location.href).href;
  if (viewer.getAttribute("src") === src) return;
  busy.glb = !viewerFailed;
  updateBusy();
  viewer.setAttribute("src", src);
}
$("#viewer").addEventListener("load", (e) => {
  if (e.detail?.url && e.detail.url !== $("#viewer").getAttribute("src")) return; // an earlier finish's model
  busy.glb = false;
  updateBusy();
});
$("#viewer").addEventListener("error", () => {
  busy.glb = false;
  updateBusy();
  showError("Could not load the fence. Try again.");
});

// The file AR opens beyond what the 3D view loads: the USDZ on iPhone, and the GLB for Scene Viewer when the 3D
// view couldn't load it. Asking for it (HEAD) has the server build it now, not after AR Preview is tapped.
const builds = new Map(); // url -> Promise<boolean>
function build(url) {
  if (!builds.has(url)) {
    const done = fetch(url, { method: "HEAD" }).then((r) => r.ok, () => false);
    builds.set(url, done);
    done.then((ok) => ok || builds.delete(url)); // a failed build is tried again next time
  }
  return builds.get(url);
}
let arRequest = 0;
async function prepareAr() {
  const request = ++arRequest;
  const finish = currentFinish();
  const urls = [quickLook && finish.usdz_url, isAndroid && viewerFailed && finish.glb_url].filter(Boolean);
  showError("");
  busy.ar = urls.length > 0;
  updateBusy();
  const ok = (await Promise.all(urls.map(build))).every(Boolean);
  if (request !== arRequest) return; // the finish or layout changed meanwhile
  busy.ar = false;
  updateBusy();
  if (!ok) showError("Could not build the fence for AR. Try again.");
}

$$("#layouts button").forEach((b) =>
  b.addEventListener("click", async () => {
    if (b.dataset.layout === state.layout) return;
    const previous = state.layout;
    state.layout = b.dataset.layout;
    $$("#layouts button").forEach((x) => x.classList.toggle("selected", x === b));
    busy.fence = true;
    updateBusy();
    let error = "";
    try {
      state.fence = await loadFence(state.layout);
    } catch (err) {
      state.layout = previous;
      error = `Could not build the fence. ${err.message}`;
    }
    busy.fence = false;
    renderPreview();
    if (error) showError(error);
  }),
);

// Quick Look's options (allowsContentScaling=0: true size) come from ArcsiteQuickLook. Scene Viewer takes them as
// query parameters: resizable=false keeps the fence at true size.
function sceneViewerUrl(glbUrl) {
  const params = new URLSearchParams({ file: new URL(glbUrl, location.href).href, mode: "ar_preferred", resizable: "false", title: "Fence" });
  const fallback = encodeURIComponent(location.href.split("#")[0]);
  return `intent://arvr.google.com/scene-viewer/1.0?${params}#Intent;scheme=https;package=com.google.android.googlequicksearchbox;action=android.intent.action.VIEW;S.browser_fallback_url=${fallback};end;`;
}

$("#ar-button").addEventListener("click", () => {
  if (isBusy()) return;
  const finish = currentFinish();
  if (quickLook) {
    ArcsiteQuickLook.open(finish.usdz_url);
  } else if (isAndroid) {
    const viewer = $("#viewer");
    if (customElements.get("model-viewer") && viewer.loaded && viewer.canActivateAR) viewer.activateAR();
    else location.href = sceneViewerUrl(finish.glb_url);
  }
});

// ---------- desktop: point to the phone ----------

async function setupShare() {
  if (quickLook || isAndroid) return;
  try {
    const url = new URL(location.pathname, (await (await fetch("/api/share")).json()).url).href;
    $("#share-url").textContent = url;
    $("#share-qr").src = `/api/qr.svg?url=${encodeURIComponent(url)}`;
    $("#no-ar").hidden = false;
  } catch {
    /* a convenience only */
  }
}

renderSizes();
setupShare();
go(1);
