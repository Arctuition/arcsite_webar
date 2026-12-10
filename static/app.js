"use strict";

// Shape definitions mirror app/deck.py (make_layout / SHAPE_DIMS); the server re-validates.
// Plan coordinates are feet: x to the right, z away from the house.
const SHAPES = {
  rect: {
    name: "Rectangle",
    defaults: { A: 12, B: 16 },
    controls: [
      { key: "A", badges: ["A", "C"], name: "Depth" },
      { key: "B", badges: ["B"], name: "Width" },
    ],
    limits: () => ({ A: [6, 30], B: [8, 40] }),
    front: "B",
  },
  angled: {
    name: "45° Angled",
    defaults: { A: 10, B: 6, C: 10 },
    controls: [
      { key: "A", badges: ["A", "E"], name: "Sides" },
      { key: "B", badges: ["B", "D"], name: "Corners" },
      { key: "C", badges: ["C"], name: "Front" },
    ],
    limits: (d) => ({
      A: [4, 24],
      B: [2, Math.min(10, Math.floor((48 - d.C) / Math.SQRT2))],
      C: [6, Math.min(30, Math.floor(48 - d.B * Math.SQRT2))],
    }),
    front: "C",
  },
  l_left: {
    name: "L-shape · Left",
    defaults: { A: 16, B: 20, C: 8, D: 10 },
    controls: [
      { key: "A", badges: ["A"], name: "Left side" },
      { key: "B", badges: ["B"], name: "Front" },
      { key: "C", badges: ["C"], name: "Right side" },
      { key: "D", badges: ["D"], name: "Back" },
    ],
    limits: (d) => ({
      A: [Math.max(10, d.C + 4), 30],
      B: [Math.max(12, d.D + 4), 40],
      C: [4, Math.min(26, d.A - 4)],
      D: [4, Math.min(36, d.B - 4)],
    }),
    front: "B",
  },
  l: {
    name: "L-shape · Right",
    defaults: { A: 8, B: 20, C: 16, D: 10 },
    controls: [
      { key: "A", badges: ["A"], name: "Left side" },
      { key: "B", badges: ["B"], name: "Front" },
      { key: "C", badges: ["C"], name: "Right side" },
      { key: "D", badges: ["D"], name: "Back" },
    ],
    limits: (d) => ({
      A: [4, Math.min(26, d.C - 4)],
      B: [Math.max(12, d.D + 4), 40],
      C: [Math.max(10, d.A + 4), 30],
      D: [4, Math.min(36, d.B - 4)],
    }),
    front: "B",
  },
  u: {
    name: "U-shape",
    defaults: { A: 16, B: 28, D: 8, E: 8, wall: 8 },
    controls: [
      { key: "A", badges: ["A", "C"], name: "Sides" },
      { key: "B", badges: ["B"], name: "Front" },
      { key: "E", badges: ["E"], name: "Back left" },
      { key: "D", badges: ["D"], name: "Back right" },
      { key: "wall", badges: [], name: "House depth", house: true },
    ],
    limits: (d) => ({
      A: [Math.max(10, d.wall + 4), 30],
      B: [Math.max(16, d.D + d.E + 6), 48],
      D: [4, Math.min(20, d.B - d.E - 6)],
      E: [4, Math.min(20, d.B - d.D - 6)],
      wall: [4, Math.min(26, d.A - 4)],
    }),
    front: "B",
  },
};

// Mirrors app/deck.py
const STAIR_WIDTH = 4;
const STAIR_MIN_EDGE = 5.5;
const STAIR_RUN = 10 / 12;
const HEIGHTS = [2, 3, 4, 6];

// freestanding: no house, every edge open and railed. hotTub: a small tub in a corner; the server picks the corner
// (app/deck.py hot_tub_place) and the plan shows it once the model is made.
const state = { step: 1, shape: null, dims: {}, height: 3, stairEdge: null, freestanding: false, hotTub: false, model: null };

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

// AR Quick Look (iPhone, iPad) comes from shared/quicklook/quicklook.js, which the Flutter SDK shares
const arSupported = ArcsiteQuickLook.isSupported();
// Android has no Quick Look; its counterpart is Google's Scene Viewer, opened with an intent link
const isAndroid = /Android/i.test(navigator.userAgent);
// Android AR runs through Google's <model-viewer> (self-hosted in static/vendor): WebXR right in the
// browser where it's supported, else Scene Viewer. Only Android needs it, so only Android loads it.
if (isAndroid) import("/static/vendor/model-viewer.min.js").catch(() => { /* the plain Scene Viewer link still works */ });

// ---------- geometry ----------

function layout(shape = state.shape, d = state.dims) {
  if (shape === "rect") {
    return { pts: [[0, 0], [0, d.A], [d.B, d.A], [d.B, 0]], labels: ["A", "B", "C", null], house: null };
  }
  if (shape === "l") {
    const w = d.B, dep = d.C, hw = w - d.D, hd = dep - d.A;
    return {
      pts: [[0, hd], [0, dep], [w, dep], [w, 0], [hw, 0], [hw, hd]],
      labels: ["A", "B", "C", "D", null, null],
      house: [0, 0, hw, hd],
    };
  }
  if (shape === "l_left") {
    // Mirror image of "l": the house sits in the top-right notch
    const w = d.B, dep = d.A, hx = d.D, hd = dep - d.C;
    return {
      pts: [[0, 0], [0, dep], [w, dep], [w, hd], [hx, hd], [hx, 0]],
      labels: ["A", "B", "C", null, null, "D"],
      house: [hx, 0, w, hd],
    };
  }
  if (shape === "u") {
    const w = d.B, dep = d.A, left = d.E, right = w - d.D;
    return {
      pts: [[0, 0], [0, dep], [w, dep], [w, 0], [right, 0], [right, d.wall], [left, d.wall], [left, 0]],
      labels: ["A", "B", "C", "D", null, null, null, "E"],
      house: [left, 0, right, d.wall],
    };
  }
  const c = d.B / Math.SQRT2, w = d.C + 2 * c;
  return {
    pts: [[0, 0], [0, d.A], [c, d.A + c], [w - c, d.A + c], [w, d.A], [w, 0]],
    labels: ["A", "B", "C", "D", "E", null],
    house: null,
  };
}

function area(pts) {
  let a = 0;
  pts.forEach((p, i) => {
    const q = pts[(i + 1) % pts.length];
    a += p[0] * q[1] - q[0] * p[1];
  });
  return a / 2;
}

function edgeInfo(lay) {
  const sign = area(lay.pts) > 0 ? 1 : -1;
  return lay.pts.map((a, i) => {
    const b = lay.pts[(i + 1) % lay.pts.length];
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const u = [(b[0] - a[0]) / len, (b[1] - a[1]) / len];
    const out = [u[1] * sign, -u[0] * sign]; // outward normal
    return { i, a, b, len, u, out, mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], label: lay.labels[i] };
  });
}

function stairRisers(height = state.height) {
  return Math.max(2, Math.ceil((height * 12) / 7.5 - 1e-9));
}

function stairPolygon(edge) {
  const depth = (stairRisers() - 1) * STAIR_RUN + 0.3;
  const h = STAIR_WIDTH / 2;
  const p = (s, t) => [edge.mid[0] + edge.u[0] * s + edge.out[0] * t, edge.mid[1] + edge.u[1] * s + edge.out[1] * t];
  const treads = [];
  for (let k = 1; k < stairRisers(); k++) treads.push([p(-h, k * STAIR_RUN), p(h, k * STAIR_RUN)]);
  return { poly: [p(-h, 0), p(h, 0), p(h, depth), p(-h, depth)], treads };
}

function stairEdges() {
  return edgeInfo(layout()).filter((e) => e.label);
}

// Why an edge can't take stairs (mirrors Layout.stair_problem), or null if it can
function stairProblem(edge) {
  if (Math.abs(edge.u[0]) > 1e-9 && Math.abs(edge.u[1]) > 1e-9) return "Angled side";
  if (edge.len < STAIR_MIN_EDGE - 1e-6) return "Too short";
  return null;
}

function canHoldStairs(edge) {
  return !stairProblem(edge);
}

function fmtFt(ft) {
  const inches = Math.round(ft * 12);
  const f = Math.floor(inches / 12), i = inches % 12;
  return i ? `${f}′ ${i}″` : `${f}′`;
}

// ---------- plan drawing ----------

// Self-contained (no page CSS) so the same SVG also works as the <img> thumbnail, light and dark
const PLAN_STYLE = `<style>
  svg{--bg:#ffffff;--deck:#eaf2ff;--ink:#1d1d1f;--board:rgba(29,29,31,.12);--house:#e5e5ea;--wall:#8e8e93;--label:#6e6e73;--accent:#007aff}
  @media (prefers-color-scheme: dark){
    svg{--bg:#1c1c1e;--deck:#10243d;--ink:#f5f5f7;--board:rgba(245,245,247,.12);--house:#2c2c2e;--wall:#8e8e93;--label:#98989f;--accent:#0a84ff}
  }
  .plan-bg{fill:var(--bg)}
  .deck{fill:var(--deck);stroke:var(--ink);stroke-width:1.75;stroke-linejoin:round}
  .boards{stroke:var(--board);stroke-width:.6;fill:none}
  .house-fill{fill:var(--house)}
  .house{stroke:var(--wall);stroke-width:4;stroke-linecap:round}
  .house-label{fill:var(--label);font:600 10px -apple-system,sans-serif;letter-spacing:.08em}
  .tub{fill:var(--accent);fill-opacity:.28;stroke:var(--ink);stroke-width:1.25}
  .tub-label{fill:var(--ink);font:600 9px -apple-system,sans-serif}
  .stairs{fill:var(--bg);stroke:var(--ink);stroke-width:1.5}
  .tread{stroke:var(--ink);stroke-width:1;opacity:.5}
  .edge-on{stroke:var(--accent);stroke-width:4;stroke-linecap:round}
  .badge circle{fill:var(--bg);stroke:var(--ink);stroke-width:1.5}
  .badge text{fill:var(--ink);font:700 11px -apple-system,sans-serif}
  .badge.on circle{fill:var(--accent);stroke:var(--accent)}
  .badge.on text{fill:#ffffff}
  .badge.off{opacity:.3}
  .badge.pick{cursor:pointer}
</style>`;

// tub: also the hot tub of the model just made (the review step's plan)
function planSvg({ stairs = false, pick = false, standalone = false, tub = false } = {}) {
  const lay = layout();
  const edges = edgeInfo(lay);
  const stairEdge = stairs && state.stairEdge && edges.find((e) => e.label === state.stairEdge);
  const stairShape = stairEdge ? stairPolygon(stairEdge) : null;

  // Fit everything (deck, house band, stairs) into the view
  const W = 320, H = 250, pad = 30, houseBand = 22;
  const all = [...lay.pts, ...(stairShape ? stairShape.poly : [])];
  const minX = Math.min(...all.map((p) => p[0])), maxX = Math.max(...all.map((p) => p[0]));
  const minZ = Math.min(...all.map((p) => p[1])), maxZ = Math.max(...all.map((p) => p[1]));
  const s = Math.min((W - 2 * pad) / (maxX - minX), (H - 2 * pad - houseBand) / (maxZ - minZ));
  const ox = (W - (maxX - minX) * s) / 2 - minX * s;
  const oy = pad + houseBand + (H - 2 * pad - houseBand - (maxZ - minZ) * s) / 2 - minZ * s;
  const X = (x) => +(ox + x * s).toFixed(1), Y = (z) => +(oy + z * s).toFixed(1);
  const pts = (poly) => poly.map(([x, z]) => `${X(x)},${Y(z)}`).join(" ");

  // House: a gray band behind the deck, plus the notch it sits in for L / U shapes; none for a freestanding deck
  const deckW = Math.max(...lay.pts.map((p) => p[0]));
  let house = `<rect class="house-fill" x="${X(0) - 12}" y="${Y(0) - houseBand}" width="${X(deckW) - X(0) + 24}" height="${houseBand}"/>`;
  let houseLabel = [(X(0) + X(deckW)) / 2, Y(0) - houseBand / 2 + 4];
  if (lay.house) {
    const [x0, z0, x1, z1] = lay.house;
    const [extL, extR] = [x0 === 0 ? 12 : 0, x1 === deckW ? 12 : 0]; // the house continues past the deck's edge
    house = `<rect class="house-fill" x="${X(x0) - extL}" y="${Y(z0) - houseBand}" width="${X(x1) - X(x0) + extL + extR}" height="${Y(z1) - Y(z0) + houseBand}"/>`;
    houseLabel = [(X(x0) + X(x1) - extL + extR) / 2, (Y(z0) - houseBand + Y(z1)) / 2 + 4];
  }
  const walls = edges
    .filter((e) => !e.label)
    .map((e) => `<line class="house" x1="${X(e.a[0])}" y1="${Y(e.a[1])}" x2="${X(e.b[0])}" y2="${Y(e.b[1])}"/>`)
    .join("");
  const houseSvg = state.freestanding ? ""
    : `${house}<text class="house-label" x="${houseLabel[0]}" y="${houseLabel[1]}" text-anchor="middle">HOUSE</text>`;

  // The hot tub where the server put it: deck.furniture is in feet from the footprint's centre, y toward the house
  let tubSvg = "";
  const piece = tub && state.model?.deck.furniture?.[0];
  if (piece) {
    const xs = lay.pts.map((p) => p[0]), zs = lay.pts.map((p) => p[1]);
    const cx = (Math.min(...xs) + Math.max(...xs)) / 2 + piece.center[0];
    const cz = (Math.min(...zs) + Math.max(...zs)) / 2 - piece.center[1];
    tubSvg = `<rect class="tub" x="${X(cx - piece.width / 2)}" y="${Y(cz - piece.depth / 2)}" width="${(piece.width * s).toFixed(1)}" height="${(piece.depth * s).toFixed(1)}" rx="3"/>` +
      `<text class="tub-label" x="${X(cx)}" y="${Y(cz) + 3}" text-anchor="middle">TUB</text>`;
  }

  // Decking lines clipped to the deck
  const boards = [];
  const step = (5.625 / 12) * s;
  if (step > 2.5) for (let y = Y(minZ) + step; y < Y(maxZ); y += step) boards.push(`M${X(minX)} ${y.toFixed(1)}H${X(maxX)}`);
  const clipId = `clip-${Math.random().toString(36).slice(2, 8)}`;

  let stairsSvg = "";
  if (stairShape) {
    stairsSvg = `<polygon class="stairs" points="${pts(stairShape.poly)}"/>` +
      stairShape.treads.map(([a, b]) => `<line class="tread" x1="${X(a[0])}" y1="${Y(a[1])}" x2="${X(b[0])}" y2="${Y(b[1])}"/>`).join("");
  }
  const highlight = stairEdge
    ? `<line class="edge-on" x1="${X(stairEdge.a[0])}" y1="${Y(stairEdge.a[1])}" x2="${X(stairEdge.b[0])}" y2="${Y(stairEdge.b[1])}"/>`
    : "";

  // Letter badges just outside each open edge; on the stair edge, slid along it to clear the stairs
  const badges = edges
    .filter((e) => e.label)
    .map((e) => {
      const along = stairShape && e === stairEdge ? STAIR_WIDTH / 2 + 12 / s : 0;
      const cx = X(e.mid[0] + e.out[0] * (13 / s) + e.u[0] * along);
      const cy = Y(e.mid[1] + e.out[1] * (13 / s) + e.u[1] * along);
      const cls = ["badge"];
      if (e.label === state.stairEdge && stairs) cls.push("on");
      if (pick) cls.push(canHoldStairs(e) ? "pick" : "off");
      return `<g class="${cls.join(" ")}" data-edge="${e.label}"><circle cx="${cx}" cy="${cy}" r="9"/><text x="${cx}" y="${cy + 4}" text-anchor="middle">${e.label}</text></g>`;
    })
    .join("");

  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Deck plan"${standalone ? ` width="${W * 2}" height="${H * 2}"` : ""}>
    ${PLAN_STYLE}
    ${standalone ? `<rect class="plan-bg" width="${W}" height="${H}"/>` : ""}
    <defs><clipPath id="${clipId}"><polygon points="${pts(lay.pts)}"/></clipPath></defs>
    ${houseSvg}
    ${stairsSvg}
    <polygon class="deck" points="${pts(lay.pts)}"/>
    <path class="boards" clip-path="url(#${clipId})" d="${boards.join("")}"/>
    ${tubSvg}${state.freestanding ? "" : walls}${highlight}${badges}
  </svg>`;
}

// ---------- navigation ----------

function go(step) {
  state.step = step;
  $$(".step").forEach((s) => (s.hidden = Number(s.dataset.step) !== step));
  $$("#progress li").forEach((li, i) => li.classList.toggle("on", i < step));
  if (step !== 5) cancelPhotoRequests(); // leaving the photo screen cancels pending edits
  // Back on the photo screen with another deck: the camera answer places the deck, so it is asked for anew
  if (step === 5 && photo.source && photo.view && photo.view.modelId !== state.model.id) generate(photo.style, { fresh: true });
  ({ 2: renderDesign, 3: renderStairs, 4: renderReview, 5: renderPhoto })[step]?.();
  window.scrollTo({ top: 0 });
}

// From the first step, back leads to the entry page (Deck or Fence)
$("#back").addEventListener("click", () => (state.step === 1 ? location.assign("/") : go(state.step - 1)));

// ---------- step 1: shape ----------

function renderShapes() {
  const box = $("#shapes");
  box.innerHTML = "";
  for (const [key, def] of Object.entries(SHAPES)) {
    const btn = document.createElement("button");
    btn.className = "card choice";
    btn.dataset.shape = key;
    btn.innerHTML = `<span class="shape-thumb">${thumbSvg(key)}</span>
      <span class="card-title">${def.name}</span>`;
    btn.addEventListener("click", () => {
      if (state.shape !== key) {
        state.shape = key;
        state.dims = { ...def.defaults };
        state.stairEdge = def.front;
      }
      $$("[data-shape]").forEach((b) => b.classList.toggle("selected", b === btn));
      go(2);
    });
    box.appendChild(btn);
  }
}

function thumbSvg(shape) {
  const lay = layout(shape, SHAPES[shape].defaults);
  const xs = lay.pts.map((p) => p[0]), zs = lay.pts.map((p) => p[1]);
  const w = Math.max(...xs), d = Math.max(...zs);
  const s = Math.min(96 / w, 58 / d);
  const ox = (120 - w * s) / 2, oy = 22;
  const P = (poly) => poly.map(([x, z]) => `${(ox + x * s).toFixed(1)},${(oy + z * s).toFixed(1)}`).join(" ");
  let house = `<rect class="t-house" x="${ox - 8}" y="${oy - 12}" width="${w * s + 16}" height="12"/>`;
  if (lay.house) {
    const [x0, z0, x1, z1] = lay.house;
    const [extL, extR] = [x0 === 0 ? 8 : 0, x1 === w ? 8 : 0];
    house = `<rect class="t-house" x="${ox + x0 * s - extL}" y="${oy - 12}" width="${(x1 - x0) * s + extL + extR}" height="${(z1 - z0) * s + 12}"/>`;
  }
  return `<svg viewBox="0 0 120 90" class="shape-icon">${house}<polygon class="t-deck" points="${P(lay.pts)}"/></svg>`;
}

// ---------- step 2: design ----------

function clampDims() {
  // Re-clamp until stable: limits depend on the other dimensions
  const def = SHAPES[state.shape];
  for (let pass = 0; pass < 4; pass++) {
    const lim = def.limits(state.dims);
    for (const [k, [lo, hi]] of Object.entries(lim)) state.dims[k] = Math.min(Math.max(state.dims[k], lo), hi);
  }
}

function renderDesign() {
  const def = SHAPES[state.shape];
  $("#design-plan").innerHTML = planSvg();

  const lim = def.limits(state.dims);
  const fields = $("#fields");
  fields.innerHTML = "";
  for (const ctl of def.controls) {
    const el = document.createElement("div");
    el.className = "field";
    const notch = ctl.house && state.freestanding; // with no house, its place is a notch in the deck
    const badges = ctl.house
      ? (notch ? "" : `<span class="badge-chip house">⌂</span>`)
      : ctl.badges.map((b) => `<span class="badge-chip">${b}</span>`).join("");
    const name = notch ? "Notch depth" : ctl.name;
    el.innerHTML = `
      <div class="field-label">${badges}<span>${name}</span></div>
      <div class="stepper">
        <button type="button" aria-label="Decrease ${ctl.name}">−</button>
        <output>${state.dims[ctl.key]}′</output>
        <button type="button" aria-label="Increase ${ctl.name}">+</button>
      </div>`;
    const [dec, inc] = $$("button", el);
    const [lo, hi] = lim[ctl.key];
    dec.disabled = state.dims[ctl.key] <= lo;
    inc.disabled = state.dims[ctl.key] >= hi;
    const bump = (delta) => {
      state.dims[ctl.key] = Math.min(Math.max(state.dims[ctl.key] + delta, lo), hi);
      clampDims();
      renderDesign();
    };
    dec.addEventListener("click", () => bump(-1));
    inc.addEventListener("click", () => bump(1));
    fields.appendChild(el);
  }

  const heights = $("#heights");
  heights.innerHTML = "";
  HEIGHTS.forEach((h) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = `${h} ft`;
    b.classList.toggle("selected", state.height === h);
    b.addEventListener("click", () => {
      state.height = h;
      renderDesign();
    });
    heights.appendChild(b);
  });

  // Two-way choices, drawn like the heights
  const choice = (box, key, labels) => {
    box.innerHTML = "";
    labels.forEach((label, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = label;
      b.classList.toggle("selected", state[key] === !!i);
      b.addEventListener("click", () => {
        state[key] = !!i;
        renderDesign();
      });
      box.appendChild(b);
    });
  };
  choice($("#standing"), "freestanding", ["Against the house", "Freestanding"]);
  choice($("#hot-tub"), "hotTub", ["None", "In a corner"]);
}

$("#to-stairs").addEventListener("click", () => go(3));

// ---------- step 3: stairs ----------

function ensureStairEdge() {
  // null means "no stairs" and is kept; a side that can no longer take stairs falls back to the front
  if (!state.stairEdge) return;
  const edges = stairEdges();
  const current = edges.find((e) => e.label === state.stairEdge);
  if (current && canHoldStairs(current)) return;
  const front = edges.find((e) => e.label === SHAPES[state.shape].front && canHoldStairs(e));
  state.stairEdge = (front || edges.find(canHoldStairs) || {}).label || null;
}

function renderStairs() {
  ensureStairEdge();
  $("#gen-error").hidden = true;
  const plan = $("#stairs-plan");
  plan.innerHTML = planSvg({ stairs: true, pick: true });
  $$(".badge.pick", plan).forEach((g) => g.addEventListener("click", () => pickStairs(g.dataset.edge)));

  const box = $("#edge-choices");
  box.innerHTML = "";
  const none = document.createElement("button");
  none.type = "button";
  none.className = "edge-choice";
  none.classList.toggle("selected", !state.stairEdge);
  none.textContent = "No stairs";
  none.addEventListener("click", () => pickStairs(null));
  box.appendChild(none);
  for (const e of stairEdges()) {
    const problem = stairProblem(e);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "edge-choice";
    b.disabled = !!problem;
    b.classList.toggle("selected", e.label === state.stairEdge);
    b.innerHTML = `<span class="badge-chip">${e.label}</span><span>${fmtFt(e.len)}</span>${problem ? `<small>${problem}</small>` : ""}`;
    b.addEventListener("click", () => pickStairs(e.label));
    box.appendChild(b);
  }
}

function pickStairs(label) {
  // Tapping the selected side again removes the stairs
  state.stairEdge = label === state.stairEdge ? null : label;
  renderStairs();
}

// Generating the model happens on the way to the review step
$("#to-review").addEventListener("click", async () => {
  const btn = $("#to-review");
  btn.disabled = true;
  btn.textContent = "Generating model…";
  $("#gen-error").hidden = true;
  try {
    const res = await fetch("/api/models", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        shape: state.shape, dims: state.dims, height_ft: state.height, stair_edge: state.stairEdge,
        freestanding: state.freestanding, hot_tub: state.hotTub,
      }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail?.[0]?.msg || `Server returned ${res.status}`);
    }
    state.model = await res.json();
    go(4);
  } catch (err) {
    $("#gen-error").textContent = `Could not generate the model. ${err.message}`;
    $("#gen-error").hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = "Continue";
  }
});

// ---------- step 4: review ----------

function renderReview() {
  $("#ar-link").href = isAndroid ? sceneViewerUrl(state.model.glb_url) : ArcsiteQuickLook.buildUrl(state.model.url);
  // WebXR and Scene Viewer both need HTTPS
  $("#ar-https").hidden = !(isAndroid && location.protocol !== "https:");
  $("#ar-diag").hidden = true;
  $("#ar-3d").classList.remove("shown");
  if (isAndroid) $("#ar-viewer").src = new URL(state.model.glb_url, location.href).href;
  $("#ar-thumb").src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(planSvg({ stairs: true, standalone: true, tub: true }));
}

// Quick Look's options (allowsContentScaling=0: true scale) are set by ArcsiteQuickLook.buildUrl.
// Scene Viewer takes its options as query parameters: resizable=false locks the model at true scale.
// The intent goes to the Google app, which Android phones sold in the US come with (and which
// <model-viewer> uses too). ar_preferred opens straight into AR; where Google Play Services for AR is
// missing, Scene Viewer offers to install it or shows the model in 3D instead. (Sending the intent to
// com.google.ar.core in ar_only mode skips the Google app, but fails outright without ARCore.)
// Without the Google app, the browser follows the fallback back to this page with #ar-unavailable,
// which the diagnostics below pick up.
const AR_UNAVAILABLE_HASH = "#ar-unavailable";
function sceneViewerUrl(glbUrl) {
  const params = new URLSearchParams({ file: new URL(glbUrl, location.href).href, mode: "ar_preferred", resizable: "false", title: "Deck" });
  const fallback = encodeURIComponent(location.href.split("#")[0] + AR_UNAVAILABLE_HASH);
  return `intent://arvr.google.com/scene-viewer/1.0?${params}#Intent;scheme=https;package=com.google.android.googlequicksearchbox;action=android.intent.action.VIEW;S.browser_fallback_url=${fallback};end;`;
}

// ---------- Android AR launch and diagnostics ----------
// AR Preview on Android goes through <model-viewer> once it has the model: WebXR in the browser where
// it's supported, and if that fails, model-viewer itself falls back to Scene Viewer (Google app intent,
// resizable=false from ar-scale="fixed"). Until model-viewer is ready the link's own Scene Viewer
// intent runs instead. When nothing opens, the deck is shown in 3D on the page.
//
// Either way the page reports what happened to the server, which appends it to
// generated/diagnostics.jsonl next to every model download: model-viewer's ar-status events, page
// visibility (Scene Viewer sends the page to the background) and the intent fallbacks. The outcome
// goes out as soon as it is known and the slower environment checks follow in a second report with
// the same ID, so a quick outcome never cuts them short.
const AR_OPEN_TIMEOUT_MS = { "model-viewer": 10000, link: 3000 };  // WebXR may first ask for the camera
const MODEL_VIEWER_FALLBACK_HASH = "#model-viewer-no-ar-fallback";  // model-viewer's Scene Viewer fallback
const IN_APP_BROWSER = /MicroMessenger|WeChat|QQ\/|MQQBrowser|UCBrowser|baiduboxapp|Quark|DingTalk|Lark|Feishu|HuaweiBrowser|HeyTapBrowser|MiuiBrowser|VivoBrowser|SamsungBrowser|Weibo/i;

$("#ar-link").addEventListener("click", (e) => {
  if (!isAndroid) return;
  const viewer = $("#ar-viewer");
  const ready = !!customElements.get("model-viewer") && viewer.loaded && viewer.canActivateAR;
  if (ready) {
    e.preventDefault();
    viewer.activateAR();
  }
  diagnoseArLaunch(ready ? "model-viewer" : "link", viewer);
});

function showDeckIn3D(message) {
  $("#ar-diag").textContent = message;
  $("#ar-diag").hidden = false;
  if ($("#ar-viewer").loaded) $("#ar-3d").classList.add("shown");
}

function diagnoseArLaunch(path, viewer) {
  const id = Math.random().toString(36).slice(2, 8);
  const t0 = performance.now();
  const events = [];
  let sent = false;
  collectArEnv().then((env) => postDiag({ id, kind: "env", ...env }));

  const send = (outcome) => {
    if (sent) return;
    sent = true;
    for (const [target, type, fn] of listeners) target.removeEventListener(type, fn);
    postDiag({ id, kind: "outcome", path, outcome, events, viewer: { loaded: viewer.loaded, canActivateAR: viewer.canActivateAR } });
  };
  const mark = (name) => {
    events.push({ name, ms: Math.round(performance.now() - t0) });
    if (name === "visibility:hidden" || name === "pagehide") send("left_page");
  };
  const onArStatus = (e) => {
    mark(`ar-status:${e.detail.status}`);
    // A failed WebXR session isn't the end: model-viewer goes on to Scene Viewer by itself
    if (e.detail.status === "session-started") send("webxr");
  };
  // An intent's fallback brings the browser back with a hash: no Google app, or Scene Viewer failed
  const onHash = () => {
    if (location.hash !== AR_UNAVAILABLE_HASH && location.hash !== MODEL_VIEWER_FALLBACK_HASH) return;
    mark(`fallback:${location.hash}`);
    if (location.hash === AR_UNAVAILABLE_HASH) history.replaceState(null, "", location.pathname + location.search);
    send("fallback");
    showDeckIn3D(`AR isn't available on this phone. Here's the deck in 3D (ID ${id}).`);
  };
  const listeners = [
    [document, "visibilitychange", () => mark(`visibility:${document.visibilityState}`)],
    [window, "pagehide", () => mark("pagehide")],
    [window, "blur", () => mark("blur")],
    [window, "hashchange", onHash],
    [viewer, "ar-status", onArStatus],
  ];
  for (const [target, type, fn] of listeners) target.addEventListener(type, fn);

  $("#ar-diag").hidden = true;
  setTimeout(() => {
    if (sent) return;
    send("stayed");
    showDeckIn3D(`AR didn't open. Here's the deck in 3D (ID ${id}).`);
  }, AR_OPEN_TIMEOUT_MS[path]);
}

async function postDiag(report) {
  const body = JSON.stringify(report);
  // keepalive / sendBeacon so the report survives the page being backgrounded or closed
  try {
    await fetch("/api/diag", { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: true });
  } catch {
    navigator.sendBeacon?.("/api/diag", new Blob([body], { type: "application/json" }));
  }
}

async function collectArEnv() {
  const glb = new URL(state.model.glb_url, location.href).href;
  const env = {
    page: location.href,
    secureContext: window.isSecureContext,
    ua: navigator.userAgent,
    inAppBrowser: IN_APP_BROWSER.test(navigator.userAgent) ? navigator.userAgent.match(IN_APP_BROWSER)[0] : null,
    language: navigator.language,
    screen: `${screen.width}x${screen.height}@${devicePixelRatio}`,
    intent: $("#ar-link").href,
    glb,
  };
  const probes = [
    // Can the model be downloaded at all, and with what type? (marked so the server log tells it apart)
    (async () => {
      const t = performance.now();
      try {
        const r = await fetch(`${glb}?probe=1`, { method: "HEAD", cache: "no-store" });
        env.glbProbe = { status: r.status, type: r.headers.get("content-type"), bytes: r.headers.get("content-length"), ms: Math.round(performance.now() - t) };
      } catch (err) {
        env.glbProbe = { error: String(err) };
      }
    })(),
    // Browser and phone model, where the browser offers them
    (async () => {
      try {
        const d = navigator.userAgentData;
        if (d) env.uaData = { mobile: d.mobile, platform: d.platform, ...(await d.getHighEntropyValues(["model", "platformVersion", "fullVersionList"])) };
      } catch (err) {
        env.uaData = { error: String(err) };
      }
    })(),
    // WebXR AR support in Chrome implies ARCore (Google Play Services for AR) is installed
    (async () => {
      try {
        env.webxrAr = navigator.xr ? await navigator.xr.isSessionSupported("immersive-ar") : "no navigator.xr";
      } catch (err) {
        env.webxrAr = String(err);
      }
    })(),
  ];
  // A check that hangs shouldn't hold back the rest: send what is known after 5 s
  const done = await Promise.race([Promise.all(probes).then(() => true), new Promise((r) => setTimeout(() => r(false), 5000))]);
  if (!done) env.incomplete = true;
  return env;
}

// ---------- step 5: show in photo ----------
// The canvas's flow (arcsite_flutter's DeckAiRenderController._renderLocal): POST /api/deck/analyze finds the camera
// the photo was taken from and where the deck goes along the wall; this page draws the deck's GLB from that camera on
// transparent pixels, twice (the deck alone, and with the ground, which casts its shadow and cuts away what is under
// the ground); POST /api/deck/render then blends that deck into the photo. The deck is kept exactly as drawn; the image
// model only lights it and casts its shadows. Another style is the same camera with the boards recoloured, so the deck
// stays where it was; Try Again asks for the camera anew, which can put a wrong one right. Every result is kept.

const MAX_PHOTO = 2048; // the long side the server analyses at (the canvas sends 2048 too)
const photo = {
  styles: [], // DECK_STYLES
  style: "english-country-cottage",
  source: null, // {blob, url, width, height}
  results: [], // [{id, style, blob, url}]
  selectedId: null,
  showingOriginal: false,
  pending: new Map(), // style id -> AbortController
  error: null,
  view: null, // /api/deck/analyze answer: {job, width, height, camera, wall}
  analyzing: null, // AbortController of the analysis
};
let resultSeq = 0;


const styleTitle = (id) => photo.styles.find((s) => s.id === id)?.title || id;
const selectedResult = () => photo.results.find((r) => r.id === photo.selectedId) || null;

$("#show-in-photo").addEventListener("click", () => $("#photo-input").click());
$("#photo-new").addEventListener("click", () => $("#photo-input").click());

$("#photo-input").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  event.target.value = ""; // allow picking the same photo again
  if (!file) return;
  let source;
  try {
    source = await downscale(file);
  } catch {
    photo.error = "That file isn't a photo we can read.";
    renderPhoto();
    return;
  }
  resetPhoto();
  photo.source = source;
  if (state.step !== 5) go(5);
  generate(photo.style, { fresh: true });
});

async function downscale(file) {
  // An <img> applies the EXIF orientation, so the canvas copy comes out upright
  const url = URL.createObjectURL(file);
  try {
    // onload rather than img.decode(): decode() can stall while the page is in the background
    const img = new Image();
    await new Promise((resolve, reject) => {
      img.onload = resolve;
      img.onerror = reject;
      img.src = url;
    });
    const scale = Math.min(1, MAX_PHOTO / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
    if (!blob) throw new Error("encode failed");
    return { blob, url: URL.createObjectURL(blob), width: canvas.width, height: canvas.height };
  } finally {
    URL.revokeObjectURL(url);
  }
}

function cancelPhotoRequests() {
  photo.pending.forEach((controller) => controller.abort());
  photo.pending.clear();
  photo.analyzing?.abort();
  photo.analyzing = null;
}

function resetPhoto() {
  cancelPhotoRequests();
  if (photo.source) URL.revokeObjectURL(photo.source.url);
  photo.results.forEach((r) => URL.revokeObjectURL(r.url));
  Object.assign(photo, { source: null, results: [], selectedId: null, showingOriginal: false, error: null, view: null });
}

const toBase64 = (blob) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });

async function postJson(url, body, signal) {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(typeof data.detail === "string" ? data.detail : `Server returned ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

// The camera the photo was taken from, for this photo and this deck
async function analyze(signal) {
  const view = await postJson("/api/deck/analyze", { photo: await toBase64(photo.source.blob), deck: state.model.deck, one_shot: false }, signal);
  if (!view.job || !view.camera) throw new Error("the server's analysis has no camera");
  return view;
}

// One rendering in [style]: [fresh] asks for the camera anew (a new photo, Try Again); otherwise the last camera is
// drawn from again, as when only the style changed. A job the server has let go (404) is analysed again once.
async function generate(style, { fresh = false } = {}) {
  if (photo.pending.has(style)) return;
  const controller = new AbortController();
  photo.pending.set(style, controller);
  photo.error = null;
  const source = photo.source;
  renderPhoto();
  try {
    let view = fresh ? null : photo.view;
    for (let attempt = 0; ; attempt++) {
      if (!view) {
        photo.analyzing = controller;
        renderPhoto();
        view = { ...(await analyze(controller.signal)), modelId: state.model.id };
        if (photo.source !== source) return;
        photo.view = view;
        photo.analyzing = null;
        renderPhoto();
      }
      const shots = await drawDeck(view, style);
      try {
        const answer = await postJson("/api/deck/render", {
          job: view.job, deck_png: await toBase64(shots.deck), ground_png: await toBase64(shots.ground), style,
          ...(shots.detail ? { detail_png: await toBase64(shots.detail) } : {}),
        }, controller.signal);
        if (photo.source !== source) return;
        const bytes = Uint8Array.from(atob(answer.image), (c) => c.charCodeAt(0));
        const blob = new Blob([bytes], { type: answer.mime || "image/jpeg" });
        const result = { id: ++resultSeq, style, blob, url: URL.createObjectURL(blob) };
        photo.results.push(result);
        if (photo.style === style || !selectedResult()) {
          photo.selectedId = result.id;
          photo.showingOriginal = false;
        }
        return;
      } catch (err) {
        if (err.status === 404 && attempt === 0) {
          view = photo.view = null; // the job expired: the photo is analysed again
          continue;
        }
        throw err;
      }
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    photo.error = `${styleTitle(style)}: ${err.message}`;
  } finally {
    if (photo.analyzing === controller) photo.analyzing = null;
    if (photo.pending.get(style) === controller) photo.pending.delete(style);
    renderPhoto();
  }
}

// ---------- drawing the deck from the photo's camera (three.js) ----------

// The canvas's five deck styles (arcsite_flutter/appfw_assets/deck_styles/<id>.json, as the 3D view draws them),
// per part of the GLB: the painted parts in their sRGB colour, the wood ones in the mean colour of their texture
// (the boards: three of its eight board variants, darker to lighter). Footings are not drawn.
const DECK_STYLES = [
  { id: "coastal-escape", title: "Coastal Escape", colors: {
    decking_a: "#948c85", decking_b: "#9b938b", decking_c: "#a29b92", riser: "#999189", fascia: "#e7e7e5", framing: "#847c63",
    rail_post: "#eaeae7", rail: "#eaeae7", baluster: "#353638" } },
  { id: "modern-minimalist", title: "Modern Minimalist", colors: {
    decking_a: "#50504a", decking_b: "#55544d", decking_c: "#595951", riser: "#54534d", fascia: "#464646", framing: "#847c63",
    rail_post: "#2c2c2e", rail: "#2c2c2e", baluster: "#2c2c2e" } },
  { id: "english-country-cottage", title: "English Country Cottage", colors: {
    decking_a: "#84796a", decking_b: "#89806f", decking_c: "#8f8772", riser: "#887e6d", fascia: "#e5e1d6", framing: "#847c63",
    rail_post: "#e7e6e1", rail: "#e7e6e1", baluster: "#e7e6e1" } },
  { id: "scandinavian-hygge", title: "Scandinavian Hygge", metal: ["baluster"], colors: {
    decking_a: "#a08f76", decking_b: "#a8977f", decking_c: "#af9e86", riser: "#a5947c", fascia: "#a5947c", framing: "#847c63",
    rail_post: "#ae9e84", rail: "#ae9e84", baluster: "#c4c5c7" } },
  { id: "natural-rustic", title: "Natural Rustic", colors: {
    decking_a: "#7a4630", decking_b: "#804e32", decking_c: "#855334", riser: "#7e4a31", fascia: "#7e4a31", framing: "#847c63",
    rail_post: "#3f352c", rail: "#3f352c", baluster: "#272729" } },
];
photo.styles = DECK_STYLES;
let threeModules = null;
const loadThree = () =>
  (threeModules ??= Promise.all([import("three"), import("three/addons/loaders/GLTFLoader.js")]).then(([THREE, loader]) => ({
    THREE, GLTFLoader: loader.GLTFLoader,
  })));

// The deck alone and the deck on the ground, as PNG blobs at the photo's size, and the deck alone close up from
// analyze's detail camera when it sent one. The camera is in the deck's plan frame
// (feet, z up; deck.canvas_deck): GLB meters are (x, z, -y) * 0.3048. The footings (concrete) are never drawn.
async function drawDeck(view, style) {
  const { THREE, GLTFLoader } = await loadThree();
  const gltf = await new GLTFLoader().loadAsync(state.model.glb_url);
  const deck = gltf.scene;
  const look = DECK_STYLES.find((s) => s.id === style);
  deck.traverse((o) => {
    if (!o.isMesh) return;
    const part = o.material?.name;
    if (part === "concrete") o.visible = false;
    o.castShadow = o.receiveShadow = true;
    if (look?.colors[part]) {
      o.material = o.material.clone();
      o.material.color.set(look.colors[part]);
      if (look.metal?.includes(part)) Object.assign(o.material, { metalness: 0.6, roughness: 0.35 });
    }
  });
  const scene = new THREE.Scene();
  scene.add(deck);
  const box = new THREE.Box3().setFromObject(deck);
  const centre = box.getCenter(new THREE.Vector3());
  const radius = box.getSize(new THREE.Vector3()).length() / 2 + 2;
  scene.add(new THREE.HemisphereLight(0xffffff, 0x8c8a80, 1.3));
  // The photo's sun when the server read one (analyze's light: toward it in the plan frame, its share of this one),
  // so the deck's shading and shadows agree with the photo's; else one from the front left.
  const toward = view.light?.sun ? new THREE.Vector3(view.light.sun[0], view.light.sun[2], -view.light.sun[1])
    : new THREE.Vector3(-0.5, 1, 0.6);
  const sun = new THREE.DirectionalLight(0xffffff, 2.4 * (view.light?.sunShare ?? 1));
  sun.position.copy(centre).add(toward.normalize().multiplyScalar(radius * 3));
  sun.target.position.copy(centre);
  sun.castShadow = true;
  sun.shadow.mapSize.set(4096, 4096);
  Object.assign(sun.shadow.camera, { left: -radius * 1.5, right: radius * 1.5, top: radius * 1.5, bottom: -radius * 1.5, near: 0.5, far: radius * 8 });
  sun.shadow.bias = -0.0005;
  scene.add(sun, sun.target);
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(400, 400), new THREE.MeshStandardMaterial({ color: 0x9aa58b, roughness: 1 }));
  ground.rotation.x = -Math.PI / 2;
  ground.receiveShadow = true;

  const FT = 0.3048;
  const at = ([x, y, z]) => new THREE.Vector3(x * FT, z * FT, -y * FT);
  const cameraOf = (c, w, h) => {
    const camera = new THREE.PerspectiveCamera(c.fovDeg, w / h, 0.05, 2000);
    camera.position.copy(at(c.eye));
    camera.up.copy(at(c.up).normalize());
    camera.lookAt(at(c.target));
    return camera;
  };
  const { camera: c, width: w, height: h, detail } = view;
  let camera = cameraOf(c, w, h);

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
  try {
    renderer.setPixelRatio(1);
    renderer.setSize(w, h, false);
    renderer.setClearColor(0x000000, 0);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    const shot = () => {
      renderer.render(scene, camera);
      return new Promise((resolve, reject) => renderer.domElement.toBlob((b) => (b ? resolve(b) : reject(new Error("the 3D view drew nothing"))), "image/png"));
    };
    const deckShot = await shot();
    scene.add(ground);
    const groundShot = await shot();
    // The deck alone close up from the photo's own eye, when the server sent a camera for it: the image model sees
    // the deck's parts by it. The rendering goes on without it.
    let detailShot = null;
    if (detail?.camera && detail.width && detail.height) {
      scene.remove(ground);
      camera = cameraOf(detail.camera, detail.width, detail.height);
      renderer.setSize(detail.width, detail.height, false);
      detailShot = await shot().catch(() => null);
    }
    return { deck: deckShot, ground: groundShot, detail: detailShot };
  } finally {
    renderer.dispose();
    renderer.forceContextLoss();
  }
}

function chooseStyle(style) {
  photo.style = style;
  const existing = [...photo.results].reverse().find((r) => r.style === style);
  if (existing) {
    photo.selectedId = existing.id;
    photo.showingOriginal = false;
  } else if (photo.source) {
    generate(style);
  }
  renderPhoto();
}

function renderPhoto() {
  const selected = selectedResult();
  const busy = photo.pending.has(photo.style);
  if ($("#photo-original").src !== (photo.source?.url || "")) $("#photo-original").src = photo.source?.url || "";
  if (selected && $("#photo-result").dataset.id !== String(selected.id)) {
    $("#photo-result").src = selected.url;
    $("#photo-result").dataset.id = selected.id;
  }
  $("#photo-result").hidden = !selected || photo.showingOriginal;
  $("#photo-tag").hidden = !(selected && photo.showingOriginal);
  $("#photo-busy").hidden = !busy;
  $("#photo-busy-text").textContent = photo.analyzing ? "Finding the camera…" : `Adding ${styleTitle(photo.style)} deck…`;

  $("#photo-styles").innerHTML = photo.styles
    .map((s) => {
      const cls = ["chip", s.id === photo.style && "selected", photo.pending.has(s.id) && "pending"].filter(Boolean).join(" ");
      return `<button type="button" class="${cls}" data-style="${s.id}">${s.title}</button>`;
    })
    .join("");
  $$("#photo-styles .chip").forEach((b) => b.addEventListener("click", () => chooseStyle(b.dataset.style)));

  const thumbs = $("#photo-thumbs");
  thumbs.hidden = photo.results.length + photo.pending.size < 2;
  thumbs.innerHTML =
    photo.results
      .map((r) => `<button type="button" class="thumb${r.id === photo.selectedId ? " selected" : ""}" data-id="${r.id}"><img src="${r.url}" alt=""><span>${styleTitle(r.style)}</span></button>`)
      .join("") +
    [...photo.pending.keys()].map((s) => `<span class="thumb"><span class="thumb-box"><span class="spinner small"></span></span><span>${styleTitle(s)}</span></span>`).join("");
  $$("#photo-thumbs .thumb[data-id]").forEach((b) =>
    b.addEventListener("click", () => {
      const r = photo.results.find((x) => x.id === Number(b.dataset.id));
      Object.assign(photo, { selectedId: r.id, style: r.style, showingOriginal: false });
      renderPhoto();
    })
  );

  $("#photo-error").hidden = !photo.error;
  $("#photo-error").textContent = photo.error || "";
  $("#photo-compare").disabled = !selected;
  $("#photo-compare").textContent = photo.showingOriginal ? "Result" : "Original";
  $("#photo-retry").disabled = !photo.source || busy;
  $("#photo-save").disabled = !selected;
}

$("#photo-compare").addEventListener("click", () => {
  photo.showingOriginal = !photo.showingOriginal;
  renderPhoto();
});

// Try Again asks for the camera anew in the current style; earlier results stay in the strip
$("#photo-retry").addEventListener("click", () => generate(photo.style, { fresh: true }));

$("#photo-save").addEventListener("click", async () => {
  const { blob, url, style } = selectedResult();
  const name = `deck-${style}.${blob.type === "image/png" ? "png" : "jpg"}`;
  const file = new File([blob], name, { type: blob.type });
  // The share sheet ("Save Image") needs HTTPS; over plain HTTP fall back to a download
  if (navigator.canShare?.({ files: [file] })) {
    try {
      await navigator.share({ files: [file] });
    } catch {
      /* dismissed */
    }
    return;
  }
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
});

// ---------- desktop: point to the phone ----------

async function setupShare() {
  if (arSupported || isAndroid) return;
  try {
    const url = new URL(location.pathname, (await (await fetch("/api/share")).json()).url).href;
    $("#share-url").textContent = url;
    $("#share-qr").src = `/api/qr.svg?url=${encodeURIComponent(url)}`;
    $("#no-ar").hidden = false;
  } catch {
    /* sharing is a convenience; ignore */
  }
}

renderShapes();
setupShare();
go(1);
