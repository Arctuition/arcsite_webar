"""The photo's own lawn standing in front of the gap under a low deck's edge (option B, 12-07).

A 12 in deck has no room for posts: the bottom of its rim is 3.75 in over the ground. Pasted on the photo, that gap
came out as a dead straight dark band under the deck's edge, and the deck looked as if it hovered over the grass. In
a yard the lawn stands in front of such a gap. Here, in the composite's shade only (pipeline2.compose_images), the
gap's shade within GRASS_IN inches of the ground is the shade of the ground just in front of it: the top of that
lawn is not a line but follows the photo's grass in clumps, and the top KEEP_IN inch under the deck's edge stays in
shadow. The paste-back (pipeline2.beautify_back) is not touched: the model does not keep that strip of grass as the
composite shows it, and the final picture comes out clean because the paste-back takes no shape from the answer.

Only where two rules hold, per picture column, smoothed along the foot line (lawn_gate):
  (1) the deck is low: at most LOW_DECK_IN inches, and the gap in that column at most SLOT_MAX_IN inches;
  (2) the photo's ground over FRONT_IN inches in front of the foot line is lawn by its colour (HUE, SAT_MIN, VAL_MIN).
Elsewhere the shade is the one of today, bit for bit.

Evidence (12-07): three photos, one fresh answer of the image model each; the same answer pasted back with and without
this shade, the strip under the rim went from 0.48-0.59 of the lawn's brightness to 0.72-0.89. On the 114 stored sets
of engine pictures the rules leave the 81 sets of 36 / 48 in decks unchanged, and let through 97.5% of the lawn's
cover on the 12 in ones. Not tried: photos of real hard ground; more than one answer per photo.

Ported line for line from the trial code (floating/scripts/proto.py foot_line and grass_cover, lawn_rule.py); the
numbers are fixed. Offline: nothing here asks a model."""

from __future__ import annotations

import cv2
import numpy as np

from . import camera

GRASS_IN = 2.5      # the lawn stands this many inches over the ground
RAGGED = 0.22       # grass_cover's ragged
CLUMP = 2.5         # grass_cover's clump
FUZZ_IN = 0.9       # grass_cover's fuzz_in
KEEP_IN = 0.5       # grass_cover's keep_in
LOW_DECK_IN = 14.0
SLOT_MAX_IN = 6.0
FRONT_IN = 4.0
HUE = (46.0, 150.0)
SAT_MIN = 0.25
VAL_MIN = 0.12
SMOOTH_IN = 2.0


def _lum(a):
    return a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114


def foot_line(deck: dict, cam: dict, placement: dict, size):
    """Per picture column: the row of the footprint's edge nearest the camera (the ground at the foot of the deck's
    faces), and how many px one inch of height is there; and the footprint on the ground as a mask.
    -> (yf (W,), -1 where there is none; ppi (W,); poly (H, W) bool)"""
    W, H = size
    if placement.get("main_edge") is not None:
        deck = {**deck, "main_edge": placement["main_edge"]}
    outline, _ = camera.deck_points(deck, placement)
    n = len(outline)
    yf = np.full(W, -1.0)
    ppi = np.zeros(W)
    corners = camera.project(cam, [(p[0], 0.0, p[2]) for p in outline])
    for i in range(n):
        a, b = np.array(outline[i], float), np.array(outline[(i + 1) % n], float)
        t = np.linspace(0, 1, 4000)[:, None]
        g = a + (b - a) * t
        g[:, 1] = 0.0
        up = g.copy()
        up[:, 1] = 1.0  # a foot up
        pg, pu = camera.project(cam, g), camera.project(cam, up)
        for (u, v), (_, v1) in zip(pg, pu):
            if np.isnan(u) or np.isnan(v):
                continue
            c = int(round(u))
            if 0 <= c < W and v > yf[c]:
                yf[c], ppi[c] = v, (v - v1) / 12.0
    poly = np.zeros((H, W), np.uint8)
    cv2.fillPoly(poly, [np.round(corners).astype(np.int32)], 1)
    return yf, ppi, poly > 0


def grass_cover(photo_rgb, alpha, ratio, yf, ppi, poly, grass_in=GRASS_IN, ragged=RAGGED, clump=CLUMP, fuzz_in=FUZZ_IN,
                keep_in=KEEP_IN):
    """How much of each pixel of the gap under the deck is hidden by the lawn standing in front of it (0-1), and the
    shade the lawn in front is in. The gap: the footprint's ground the deck does not cover. The lawn stands
    [grass_in] inches over the ground the deck's height is measured from. Its top is not a line: over [fuzz_in]
    inches the gap goes from hidden to open, the photo's brighter pixels first (blade tips catching the light), and
    the height itself follows the photo's grass in clumps [clump] px wide, by [ragged] of it. The top [keep_in] inch
    under the deck stays open, so the deck's edge never lies straight on lit grass. -> (cover, gap, front)"""
    H, W = alpha.shape
    L = _lum(photo_rgb)
    on = alpha > 8
    gap = poly & ~on
    cover = np.zeros((H, W), np.float32)
    front = np.ones(W, np.float32)
    cols = np.where((yf > 0) & gap.any(0))[0]
    if cols.size == 0:
        return cover, gap, front
    strip = np.zeros(W, np.float32)
    for c in cols:
        y0 = int(round(yf[c])) + 1
        y1 = min(H, y0 + max(2, int(round(grass_in * ppi[c] * 0.6))))
        strip[c] = L[y0:y1, c].mean() if y1 > y0 else L[min(H - 1, y0), c]
        f0, f1 = min(H - 1, y0 + 3), min(H, y0 + 10)
        front[c] = float(np.median(ratio[f0:f1, c])) if f1 > f0 else 1.0
    lo, hi = cols.min(), cols.max() + 1
    s = strip[lo:hi]
    dev = s - cv2.GaussianBlur(s[None, :], (0, 0), 8.0)[0]
    spread = np.sqrt(cv2.GaussianBlur((dev ** 2)[None, :], (0, 0), 25.0)[0]) + 1e-3
    n1 = cv2.GaussianBlur(np.clip(dev / spread, -2, 2)[None, :], (0, 0), clump)[0]
    fine = L - cv2.GaussianBlur(L, (0, 0), 1.5)
    fine = np.clip(fine / (np.sqrt(cv2.GaussianBlur(fine ** 2, (0, 0), 8.0)) + 1e-3), -2, 2)
    for i, c in enumerate(range(lo, hi)):
        if yf[c] <= 0:
            continue
        rows = np.where(gap[:, c])[0]
        if rows.size == 0:
            continue
        h = yf[c] - rows  # px above the foot line
        fuzz = max(2.0, fuzz_in * ppi[c])
        top = grass_in * ppi[c] * (1.0 + ragged * n1[i])
        t = (top + 0.45 * fuzz * fine[rows, c] - h) / fuzz + 0.5
        t = np.clip(t, 0, 1)
        t = t * t * (3 - 2 * t)
        # the deck's underside in this column: the lowest deck pixel above the gap's rows
        above = np.where(on[: rows.min() + 1, c])[0]
        if above.size:
            under = rows - above.max()  # px below the deck's edge
            t *= np.clip((under - keep_in * ppi[c]) / max(1.0, 0.4 * fuzz) , 0, 1)
        cover[rows, c] = t
    return cover, gap, front


def slot_height(on, yf, ppi):
    """Per column: inches from the foot line up to the lowest deck pixel above it. nan: no foot line in the column;
    inf: no deck above it. [on]: the deck's pixels (alpha > 8, after the under-ground cut)."""
    H, W = on.shape
    slot = np.full(W, np.nan, np.float32)
    for c in np.where((yf > 0) & (ppi > 0))[0]:
        rows = np.where(on[: min(H, int(np.floor(yf[c])) + 1), c])[0]
        slot[c] = (yf[c] - rows.max()) / ppi[c] if rows.size else np.inf
    return slot


def hue_sat_val(rgb):
    """rgb (..., 3) in 0-255 -> hue in degrees (0-360), saturation and value in 0-1."""
    rgb = np.asarray(rgb, np.float32)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx, mn = rgb.max(-1), rgb.min(-1)
    d = np.maximum(mx - mn, 1e-6)
    hue = np.where(mx == r, ((g - b) / d) % 6.0, np.where(mx == g, (b - r) / d + 2.0, (r - g) / d + 4.0)) * 60.0
    return hue, (mx - mn) / np.maximum(mx, 1.0), mx / 255.0


def lawn_colour(photo_rgb, yf, ppi, front_in=FRONT_IN):
    """Per column: is the photo's ground over [front_in] inches in front of the foot line the colour of a lawn.
    -> (yes (bool), the strip's median colour (W, 3); zero where there is no foot line)"""
    H, W = photo_rgb.shape[:2]
    colour = np.zeros((W, 3), np.float32)
    have = np.zeros(W, bool)
    for c in np.where((yf > 0) & (ppi > 0))[0]:
        y0 = int(round(yf[c])) + 1
        y1 = min(H, y0 + max(4, int(round(front_in * ppi[c]))))
        if y1 - y0 >= 2:
            colour[c] = np.median(photo_rgb[y0:y1, c], axis=0)
            have[c] = True
    hue, sat, val = hue_sat_val(colour)
    return have & (hue >= HUE[0]) & (hue <= HUE[1]) & (sat >= SAT_MIN) & (val >= VAL_MIN), colour


def lawn_gate(photo_rgb, on, yf, ppi, height_in):
    """Per column 0-1: how far the lawn may stand in front of the gap there. -> (gate, what was measured)"""
    W = on.shape[1]
    gate = np.zeros(W, np.float32)
    told = {"height_in": float(height_in), "columns": 0, "slot_in": None, "low": 0.0, "lawn": 0.0, "open": 0.0}
    if float(height_in) > LOW_DECK_IN:
        return gate, told
    slot = slot_height(on, yf, ppi)
    lined = ~np.isnan(slot)
    told["columns"] = int(lined.sum())
    if not lined.any():
        return gate, told
    finite = np.isfinite(slot)
    if finite.any():
        told["slot_in"] = round(float(np.median(slot[finite])), 2)
    low = finite & (slot <= SLOT_MAX_IN)
    green, _ = lawn_colour(photo_rgb, yf, ppi)
    told["low"] = round(float(low[lined].mean()), 3)
    told["lawn"] = round(float(green[lined].mean()), 3)
    cols = np.where(lined)[0]
    lo, hi = cols.min(), cols.max() + 1
    sigma = max(2.0, SMOOTH_IN * float(np.median(ppi[cols])) / 2.0)
    yes = (low & green)[lo:hi].astype(np.float32)
    g = np.clip(2.0 * cv2.GaussianBlur(yes[None, :], (0, 0), sigma)[0] - 1.0, 0.0, 1.0)
    g[g > 1.0 - 1e-4] = 1.0  # fully open is exactly 1: there the result is the ungated one bit for bit
    gate[lo:hi] = g
    told["open"] = round(float(gate[lined].mean()), 3)
    return gate, told


def in_front(ratio, photo_rgb, alpha, deck: dict, cam: dict, placement: dict):
    """The composite's shade ratio (pipeline2.shadow_ratio: float32, 1 = no shadow) with the photo's lawn standing in
    front of the gap under a low deck's edge, where the rules let it. [photo_rgb]: the photo the composite is built
    on, float32 (H, W, 3) in 0-255; [alpha]: the deck picture's alpha after the under-ground cut, uint8 (H, W);
    [deck], [cam], [placement]: the job's. -> (ratio, told: what was measured, JSON-ready). Where the rules hold
    nowhere the ratio given is returned as it is. Raises on bad input: the caller decides what a failure costs."""
    height = float(deck["height_in"])
    if height > LOW_DECK_IN:  # nothing measured: a taller deck costs nothing and is unchanged by construction
        return ratio, {"on": False, "why": "deck taller than LOW_DECK_IN", "height_in": height}
    H, W = alpha.shape
    if tuple(cam["size"]) != (W, H):
        return ratio, {"on": False, "why": f"camera size {list(cam['size'])} is not the picture's {[W, H]}",
                       "height_in": height}
    yf, ppi, poly = foot_line(deck, cam, placement, (W, H))
    gate, told = lawn_gate(photo_rgb, alpha > 8, yf, ppi, height)
    if not gate.any():
        why = ("no foot line in the picture" if not told["columns"] else
               "no column where the gap is low and the ground in front is lawn")
        return ratio, {"on": False, "why": why, **told}
    cover, gap, front = grass_cover(photo_rgb, alpha, ratio, yf, ppi, poly)
    cover = cover * gate[None, :]
    return ratio * (1 - cover) + front[None, :] * cover, {"on": True, **told, "covered_px": float(cover.sum())}
