"""A deck with no edge against the house (none drawn on a wall): the rules, as code. Meant to become
tuning/freestanding.py in arcsite_webar. Nothing here calls a model or a server.

  back_edge(deck)                  which outline edge is taken to face the house (or, with no house, away from the camera)
  notch_walls(deck)                the two edges of an L's inner corner as house walls: the deck goes round the house's corner
  house_vote(readings)             what several scene readings say the photo is of: "main", "edge", "other" or "none"
  fence_line(answer, size)         one reading's fence -> the ground's vanishing line and the camera's height (the recipe)
  fence_camera(readings, size)     the same from several readings: the middle one, when two or more agree; else None
  ground_spec(deck, size, readings)  the numbers camera.ground_camera builds the camera from, the deck's spot included
  lights(readings)                 the readings' sunlight in camera.SUN_SIDES' words

A "reading" is one answer to the scene prompt (tuning/prompts/deck-scene-v9.txt): a dict with house, ground, edge_line, light ...
Marks are [y, x] in 0-1000 of the picture's height and width, as in the wall prompt.
"""
import math
from collections import Counter

from . import multideck

HOUSES = ("main", "edge", "other", "none")
SUN_AHEAD = {"ahead": "house", "ahead-left": "house-left", "ahead-right": "house-right"}  # camera.SUN_SIDES' words
DEFAULT_HFOV = 63.0     # camera.DEFAULT_HFOV
DEFAULT_LINE = 500.0    # no fence: a level camera, the eye-level line across the picture's middle ...
DEFAULT_CAMERA_FT = 5.0  # ... held 5 ft above the ground (camera.CAMERA_FT)

FENCE_MIN_READINGS = 2  # readings that must give a usable fence line before it is believed
FENCE_AGREE = 30.0      # and the middle one must have another within this, per mille of the height at the picture's middle
FRONT_SHARE = 0.60      # of the picture's width the deck's front edge takes, when the yard is deep enough
FENCE_GAP_FT = 3.0      # the deck's back edge stays this far in front of the fence's foot
NEAR_MARGIN = 1.05      # the deck's front (stairs included) stays this much further than the nearest ground in view
SPOT_X = (350.0, 650.0)  # the deck's middle, across the picture, is kept in this range (per mille)
STAIR_RUN_FT = 0.83     # per riser, as camera.deck_points

# the recipe's guards (experiment/fence_camera.py, 12-06)
MIN_SPAN = 150.0      # the fence's two ends at least this far apart, per mille of the width
MIN_TALL = 15.0       # the fence at least this tall in the picture at each end, per mille of the height
MAX_LEAN = 30.0       # a top mark at most this far sideways from its foot mark, per mille of the width
MAX_TILT_DEG = 8.0    # a steeper line than this is not a camera someone held


# ---------------------------------------------------------------- which edge


def _unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n else (0.0, 0.0)


def back_edge(deck: dict) -> int:
    """The outline edge of a deck with no ledger or house edge that is taken as its back: against the house when the
    photo shows one, away from the camera when it does not. Opposite the stairs; with no stairs, the longest edge.
    Only edges the whole deck lies to one side of are taken (an inner edge of an L cannot stand against a wall), and
    not one a flight comes down from, unless nothing else is left. Raises ValueError for an outline that is none."""
    pts = [(float(p[0]), float(p[1])) for p in deck["outline"]]
    n = len(pts)
    if n < 3:
        raise ValueError("the deck's outline has fewer than three points")
    area = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n)) / 2
    sign = 1.0 if area >= 0 else -1.0  # the outline is walked counter-clockwise when the area is positive

    def edge(i):
        a, b = pts[i], pts[(i + 1) % n]
        return a, (b[0] - a[0], b[1] - a[1])

    def length(i):
        return math.hypot(*edge(i)[1])

    def outward(i):  # unit normal pointing out of the deck
        _, d = edge(i)
        return _unit((d[1] * sign, -d[0] * sign))

    def outer(i):  # every point of the outline on the deck's side of this edge's line
        a, _ = edge(i)
        o = outward(i)
        return length(i) > 1e-6 and all((p[0] - a[0]) * o[0] + (p[1] - a[1]) * o[1] <= 1e-6 for p in pts)

    stairs = [s for s in deck.get("stairs") or [] if isinstance(s, dict) and isinstance(s.get("edge"), int)
              and 0 <= s["edge"] < n]
    with_stairs = {s["edge"] for s in stairs}
    outers = [i for i in range(n) if outer(i)] or [i for i in range(n) if length(i) > 1e-6]
    cands = [i for i in outers if i not in with_stairs] or outers
    polys = [o["outline"] for o in multideck.others(deck)]  # the house is not where another deck of the drawing stands
    cands = [i for i in cands if not multideck.against(pts, i, polys)] or cands
    if not cands:
        raise ValueError("the deck's outline has no edge")
    sx = sum(float(s.get("width") or 1.0) * outward(s["edge"])[0] for s in stairs)
    sy = sum(float(s.get("width") or 1.0) * outward(s["edge"])[1] for s in stairs)
    if math.hypot(sx, sy) > 1e-6:  # the edge that faces most squarely away from where the stairs come down
        ux, uy = _unit((sx, sy))
        return min(cands, key=lambda i: (round(outward(i)[0] * ux + outward(i)[1] * uy, 6), -round(length(i), 6), i))
    return min(cands, key=lambda i: (-round(length(i), 6), i))


NOTCH_MIN_FT = 2.0      # each edge of the inner corner at least this long: shorter is a jog in the outline, not a wall
NOTCH_SQUARE_DEG = 15.0  # and the two within this of square to each other, as a house's corner is


def notch_walls(deck: dict) -> list:
    """For a deck with no ledger or house edge whose outline has one inner corner (an L): the two edges meeting there,
    as the house wall runs the engine exports for a deck drawn on walls ([{"edge", "a", "b", "wraps": True}], a and b
    the edge's ends in the outline's feet). In a photo of a house such a deck goes round the house's corner, the
    corner standing in the L's inner corner (the user, 12-09: his L, put with the end of its arm on the wall, stood
    out 23 ft toward the camera, apart from the house). "wraps" tells camera.place that the wall's end at the inner
    corner is the house's corner whatever the photo's reading calls that end. [] for any other outline -- none or
    several inner corners, one not square, one too short, or one a flight of stairs comes down from -- which
    keeps its back edge (back_edge)."""
    try:
        pts = [(float(p[0]), float(p[1])) for p in deck["outline"]]
    except (KeyError, TypeError, ValueError, IndexError):
        return []
    n = len(pts)
    if n < 5:
        return []
    area = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n)) / 2
    sign = 1.0 if area >= 0 else -1.0

    def turn(k):  # < 0 at an inner corner
        a, b, c = pts[k - 1], pts[k], pts[(k + 1) % n]
        return ((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) * sign

    inner = [k for k in range(n) if turn(k) < -1e-6]
    if len(inner) != 1:
        return []
    k = inner[0]
    before, after = (k - 1) % n, k
    a, b, c = pts[before], pts[k], pts[(k + 1) % n]
    la, lc = math.dist(a, b), math.dist(b, c)
    if min(la, lc) < NOTCH_MIN_FT:
        return []
    cos = ((b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])) / (la * lc)
    if abs(cos) > math.sin(math.radians(NOTCH_SQUARE_DEG)):
        return []
    stairs = {s.get("edge") for s in deck.get("stairs") or [] if isinstance(s, dict)}
    if stairs & {before, after}:
        return []
    return [{"edge": before, "a": list(a), "b": list(b), "wraps": True},
            {"edge": after, "a": list(b), "b": list(c), "wraps": True}]


# ---------------------------------------------------------------- what the photo is of


def house_vote(readings: list) -> str | None:
    """"main" when more than half of the readings that answered say so (a house wall a deck can be built against);
    else what most of the others say; None when no reading answered."""
    said = [r.get("house") for r in readings if isinstance(r, dict) and r.get("house") in HOUSES]
    if not said:
        return None
    if sum(s == "main" for s in said) * 2 > len(said):
        return "main"
    rest = Counter(s for s in said if s != "main")
    return rest.most_common(1)[0][0] if rest else "other"


# ---------------------------------------------------------------- the fence recipe


def _pt(p):
    if not (isinstance(p, (list, tuple)) and len(p) == 2):
        raise ValueError("a point is not [y, x]")
    return float(p[0]), float(p[1])


def fence_line(answer: dict, size, camera_height_ft=None, fence_height_ft=None) -> dict:
    """The recipe on one reading: at each end of the fence the eye-level line is H / h of the fence's picture height
    above its foot (H the camera's height, h the fence's, both as the reading says). {"ok": True, "horizon": [left,
    right] per mille at the picture's edges, "camera_height_ft", "fence_height_ft", "tilt_deg", "ends": [[x, foot y,
    top y, line y] x 2], "what"} or {"ok": False, "why"}. size: the photo's (width, height) in px."""
    edge = answer.get("edge_line") if isinstance(answer, dict) else None
    if not isinstance(edge, dict):
        return {"ok": False, "why": "no fence marked"}
    try:
        if len(edge["base"]) != 2 or len(edge["top"]) != 2:
            raise ValueError("not two points")
        (by0, bx0), (by1, bx1) = _pt(edge["base"][0]), _pt(edge["base"][1])
        (ty0, tx0), (ty1, tx1) = _pt(edge["top"][0]), _pt(edge["top"][1])
    except (KeyError, IndexError, TypeError, ValueError) as e:
        return {"ok": False, "why": f"marks malformed ({e})"}
    h = fence_height_ft if fence_height_ft is not None else edge.get("height_ft")
    H = camera_height_ft if camera_height_ft is not None else answer.get("camera_height_ft")
    if isinstance(h, bool) or not isinstance(h, (int, float)) or not 2.0 <= h <= 12.0:
        return {"ok": False, "why": f"fence height {h!r} not usable"}
    if isinstance(H, bool) or not isinstance(H, (int, float)) or not 1.0 <= H <= 40.0:
        return {"ok": False, "why": f"camera height {H!r} not usable"}
    if bx0 > bx1:  # left end first
        by0, bx0, by1, bx1, ty0, tx0, ty1, tx1 = by1, bx1, by0, bx0, ty1, tx1, ty0, tx0
    if bx1 - bx0 < MIN_SPAN:
        return {"ok": False, "why": f"the two ends are only {bx1 - bx0:.0f} per mille apart"}
    if by0 - ty0 < MIN_TALL or by1 - ty1 < MIN_TALL:
        return {"ok": False, "why": "the top is not above the foot"}
    if abs(tx0 - bx0) > MAX_LEAN or abs(tx1 - bx1) > MAX_LEAN:
        return {"ok": False, "why": "a top mark is not above its foot mark"}
    y0 = by0 - H * (by0 - ty0) / h
    y1 = by1 - H * (by1 - ty1) / h
    k = (y1 - y0) / (bx1 - bx0)
    left, right = y0 - k * bx0, y0 + k * (1000.0 - bx0)
    w, hh = size
    tilt = math.degrees(math.atan2((right - left) * hh / 1000.0, w))
    if abs(tilt) > MAX_TILT_DEG:
        return {"ok": False, "why": f"the line tilts {tilt:.1f} degrees"}
    return {"ok": True, "horizon": [left, right], "camera_height_ft": float(H), "fence_height_ft": float(h),
            "tilt_deg": tilt, "ends": [[bx0, by0, ty0, y0], [bx1, by1, ty1, y1]], "what": edge.get("what")}


def line_at(horizon, x_permille: float) -> float:
    """The line's height (per mille of the picture's height) at a column (per mille of the width)."""
    return horizon[0] + (horizon[1] - horizon[0]) * x_permille / 1000.0


def fence_camera(readings: list, size) -> dict | None:
    """The fence recipe over several readings of one photo: of the readings that give a usable line, the middle one by
    the line's height at the picture's middle, when there are at least FENCE_MIN_READINGS and another lies within
    FENCE_AGREE of it. None otherwise: one reading alone has marked a table for a fence (12-06, rec_cedar)."""
    lines = [ln for ln in (fence_line(r, size) for r in readings if isinstance(r, dict)) if ln["ok"]]
    if len(lines) < FENCE_MIN_READINGS:
        return None
    lines.sort(key=lambda ln: line_at(ln["horizon"], 500.0))
    i = len(lines) // 2
    mid = line_at(lines[i]["horizon"], 500.0)
    apart = min(abs(mid - line_at(ln["horizon"], 500.0)) for j, ln in enumerate(lines) if j != i)
    if apart > FENCE_AGREE:
        return None
    return {**lines[i], "readings_ok": len(lines), "apart_permille": apart}


# ---------------------------------------------------------------- where the deck stands


def _median(values):
    v = sorted(values)
    return v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2


def ground_box(readings: list) -> list | None:
    """The open ground as the readings give it, [ymin, xmin, ymax, xmax] per mille: each side's median; None without."""
    boxes = []
    for r in readings:
        b = r.get("ground") if isinstance(r, dict) else None
        if (isinstance(b, (list, tuple)) and len(b) == 4
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b) and b[2] > b[0] and b[3] > b[1]):
            boxes.append([float(v) for v in b])
    return [_median([b[k] for b in boxes]) for k in range(4)] if boxes else None


def lights(readings: list) -> list:
    """The readings' sunlight for camera.voted_light: the scene prompt says "ahead" where the wall prompt says "house"."""
    out = []
    for r in readings:
        lt = r.get("light") if isinstance(r, dict) else None
        if isinstance(lt, dict):
            sun = str(lt.get("sun", "")).lower()
            out.append({**lt, "sun": SUN_AHEAD.get(sun, sun)})
    return out


def ground_spec(deck: dict, size, readings: list, hfov_deg: float = DEFAULT_HFOV, ground_camera=None) -> dict:
    """What camera.ground_camera builds the camera from, for a deck standing on open ground in a photo with no house.
    deck: with its back edge named as its house edge ({**deck, "house": [back_edge(deck)]}).

    The camera: the fence recipe when the readings agree on one (fence_camera), else a level camera 5 ft up.
    The deck: square to the camera, its back edge away from it, its middle over the middle of the open ground (kept
    within SPOT_X), as far off as makes its front edge FRONT_SHARE of the picture's width; nearer when the fence or
    the far side of the open ground would otherwise be in its way, further when its front would leave the picture.
    Raises ValueError when no ground is in view or the yard is too shallow for the deck.
    ground_camera: camera.ground_camera (passed in by tests; imported from this package otherwise)."""
    if ground_camera is None:
        from .camera import ground_camera
    from .describe import Frame

    w, h = size
    fence = fence_camera(readings, size)
    horizon = [float(v) for v in fence["horizon"]] if fence else [DEFAULT_LINE, DEFAULT_LINE]
    height = float(fence["camera_height_ft"]) if fence else DEFAULT_CAMERA_FT
    base = {"hfov_deg": float(hfov_deg), "horizon": horizon, "camera_height_ft": height, "yaw_deg": 0.0}

    def ahead(x, y):  # how far in front of the camera the ground point seen at (x, y) is, in feet; None above the line
        try:
            return float(ground_camera(size, {**base, "spot": [x, y]})["eye"][2])
        except ValueError:
            return None

    box = ground_box(readings)
    x_s = min(max((box[1] + box[3]) / 2 if box else 500.0, SPOT_X[0]), SPOT_X[1])
    near = ahead(x_s, 1000.0)
    if near is None or near <= 0:
        raise ValueError("no ground is in view at the bottom of the picture")

    f = Frame(deck)
    xs, zs = [p[0] for p in f.points], [p[1] for p in f.points]
    width, depth = max(xs) - min(xs), max(zs)
    run = max([float(s.get("risers") or 0) * STAIR_RUN_FT for s in deck.get("stairs") or [] if isinstance(s, dict)] + [0.0])
    ideal = width / (2 * FRONT_SHARE * math.tan(math.radians(hfov_deg) / 2))  # the front edge FRONT_SHARE of the width
    front = max(ideal, near * NEAR_MARGIN + run)
    back = front + depth
    limits = []  # what the deck's back edge must stay in front of, as distances ahead of the camera
    if fence:
        (x0, by0, _, _), (x1, by1, _, _) = fence["ends"]
        foot = by0 + (by1 - by0) * (x_s - x0) / (x1 - x0)
        d = ahead(x_s, foot)
        if d is not None:
            limits.append((d - FENCE_GAP_FT, "the fence"))
    if box:
        d = ahead(x_s, box[0])
        if d is not None:
            limits.append((d, "the far side of the open ground"))
    how = (f"the front edge {FRONT_SHARE:.0%} of the picture's width" if front <= ideal + 1e-9
           else "as near as the picture's bottom edge lets it stand")
    if limits and back > min(limits)[0]:
        far, what = min(limits)
        if far - depth < near * NEAR_MARGIN + run:
            raise ValueError(f"the open ground in this photo is too shallow for this deck: {far:.0f} ft to {what}, "
                             f"and the deck needs {depth + run:.0f} ft from {near * NEAR_MARGIN:.0f} ft on")
        back, how = far, f"just in front of {what}"
    lo, hi = line_at(horizon, x_s), 1000.0  # ahead() falls from far off, just below the line, to `near` at the bottom
    for _ in range(60):
        mid = (lo + hi) / 2
        d = ahead(x_s, mid)
        if d is None or d > back:
            lo = mid
        else:
            hi = mid
    return {**base, "spot": [x_s, hi], "wall_length_ft": max(40.0, width + 10.0),
            "camera_from": "fence" if fence else "default", "placed": how, "back_ft": back,
            "fence": ({k: fence[k] for k in ("fence_height_ft", "readings_ok", "apart_permille", "what", "ends")}
                      if fence else None),
            "ground_box": box}
