"""The photo's camera, solved against the house wall a deck goes on.

1. A Gemini text model marks the wall in the photo: its ground line and ends, straight lines along it and up it, the
   side wall at a visible corner, doors (known heights) and any existing deck. Points are [y, x] in 0-1000.
2. Vanishing points give the camera's turn and tilt (and the focal length when two perpendicular directions are seen),
   the ground line gives where the wall stands, door heights (or a 5 ft camera) give the scale.

The answer is a camera in the wall frame: feet, origin on the ground at the wall's left end as seen from the yard,
x along the wall to the right, y up, z out from the wall toward the yard (where the camera stands).

  .venv/bin/python -m tuning.camera angled existing-deck   # analyses, solves and writes out/camera/<photo>.jpg overlays
"""

from __future__ import annotations

import argparse
import io
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
CACHE = HERE / "out" / "walls.json"

DOOR_FT = {"hinged": 6.67, "french": 6.67, "sliding": 6.67, "garage": 7.0}
CAMERA_FT = 5.0  # a phone held at eye level, when no door gives the scale
DEFAULT_HFOV = 63.0
HAND_HELD_FT = 5.2  # weak prior on the camera's height above the ground
HEIGHT_SIGMA_FT = 3.0
HEIGHT_WEIGHT = 5e-4  # vs the line cost: moves a straight-on camera's tilt freely, a well-constrained one hardly  # a phone's main camera, when the photo shows no two perpendicular directions

WALL_PROMPT = """\
You are measuring a photo of a house so a new deck can be drawn against one of its walls in correct perspective. \
Pick the single exterior wall a deck would attach to: a ground-level wall the camera sees well, usually the one with the \
main back or patio doors. Never pick a wall or wall section that holds garage doors or fronts a driveway; when the house \
front has a garage, pick the section beside it with the entry door or the windows. Points are [y, x] normalized to 0-1000. Be precise: these lines are used to compute the camera.
Return JSON:
{"label": a short description of that wall,
 "base_line": [[y, x], [y, x]]: the left and right ends (in the image) of the line where that wall meets the ground. \
Where bushes or furniture hide it, give where the wall would meet the ground behind them. If an existing deck or porch \
covers the bottom of the wall so the ground there cannot be seen, give null,
 "left_end": "corner" if the wall's left end in the image is a visible building corner, "cut" if the wall runs out of \
the picture or is hidden there,
 "right_end": the same for its right end,
 "top_line": [[y, x], [y, x]]: the top edge of that wall where it meets the roof or eave, its left and right ends,
 "horizontal_lines": up to 6 more long straight lines that run along that wall (siding courses, tops and bottoms of \
windows and doors, trim, a fence or deck rim fixed to it), each [[y, x], [y, x]] with the two points far apart,
 "vertical_lines": up to 6 straight vertical building edges on or at that wall (its corners, sides of doors and windows, \
downpipes), each [[y, x], [y, x]] with the two points far apart; prefer long ones such as the wall's corners from the \
ground to the eave,
 "side_wall": null, or, if a building corner of that wall is visible together with the other wall meeting it there: \
{"end": "left" or "right" (which end of the main wall), "lines": up to 4 long straight lines running along that other \
wall (its ground line, top edge, siding, window tops), each [[y, x], [y, x]]},
 "doors": [{"type": "hinged", "french", "sliding" or "garage", "box": [ymin, xmin, ymax, xmax]}] for doors in that wall \
(the box is the door opening itself, frame to frame, threshold to head),
 "existing_deck": null, or, for a deck, porch or patio already built against that wall: {"box": [ymin, xmin, ymax, xmax], \
"surface_line": [[y, x], [y, x]] the left and right ends of the line where that wall meets the deck's floor, \
"height_ft": how high that floor is above the ground (count the stair risers, about 7 inches each)},
 "light": the sunlight in the photo, read from its shadows and lit faces: {"sun": where the sun is as seen from the \
camera: "left", "right", "camera" (behind the photographer: the walls facing the camera are lit), "house" (behind the \
house: the walls facing the camera are in shade), "camera-left", "camera-right", "house-left", "house-right", \
"overhead", or "none" when there is no direct sunlight (overcast, dusk, night), \
"height": "low", "middle" or "high" (how high the sun is), "shadows": "hard", "soft" or "none" (how crisp the shadows \
the house and things cast are)}}"""


# ---------------------------------------------------------------- analysis


def analyze(name: str, jpeg: bytes, refresh: bool = False) -> dict:
    """The model's marks for one photo, cached per photo name under out/ so runs agree."""
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    if refresh or name not in cache:
        cache[name] = mark_wall(jpeg)
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(cache, indent=1))
    return cache[name]


def mark_wall(jpeg: bytes) -> dict:
    """The model's marks for a photo, uncached (raises app.gemini.GeminiError)."""
    from app import gemini

    return gemini.analyze([WALL_PROMPT, (jpeg, "image/jpeg")], timeout=120)


# ---------------------------------------------------------------- geometry helpers


def _px(pt, w: int, h: int) -> np.ndarray:
    """[y, x] in 0-1000 → pixel [u, v]."""
    return np.array([float(pt[1]) / 1000 * w, float(pt[0]) / 1000 * h])


def _segments(raw, w, h) -> list[tuple[np.ndarray, np.ndarray]]:
    out = []
    for seg in raw or []:
        try:
            a, b = _px(seg[0], w, h), _px(seg[1], w, h)
        except (TypeError, IndexError, ValueError):
            continue
        if np.linalg.norm(a - b) > 0.04 * max(w, h):
            out.append((a, b))
    return out


def _line(a, b) -> np.ndarray:
    l = np.cross([a[0], a[1], 1.0], [b[0], b[1], 1.0])
    return l / np.linalg.norm(l[:2])


def vanishing_point(segments) -> np.ndarray | None:
    """Least-squares meeting point of image lines, homogeneous (w ≈ 0 when they are parallel). Each line weighs by length."""
    if len(segments) < 2:
        return None
    rows = []
    for a, b in segments:
        rows.append(_line(a, b) * math.sqrt(np.linalg.norm(a - b)))
    _, _, vt = np.linalg.svd(np.array(rows))
    v = vt[-1]
    return v / np.linalg.norm(v)


def _direction(v: np.ndarray, f: float, c: np.ndarray) -> np.ndarray:
    """Camera-frame direction (x right, y down, z forward) of a homogeneous vanishing point."""
    d = np.array([v[0] - c[0] * v[2], v[1] - c[1] * v[2], f * v[2]])
    return d / np.linalg.norm(d)


def _focal_from(v1, v2, c) -> float | None:
    """Focal length from two vanishing points of perpendicular directions (both finite)."""
    if v1 is None or v2 is None or abs(v1[2]) < 1e-9 or abs(v2[2]) < 1e-9:
        return None
    p1, p2 = v1[:2] / v1[2] - c, v2[:2] / v2[2] - c
    f2 = -float(p1 @ p2)
    return math.sqrt(f2) if f2 > 0 else None



# ---------------------------------------------------------------- pixel lines


INSIDE_CORNER_MAX_VP = 1.0  # of the picture's width from the corner: lines that meet farther off are as good as
#                             parallel (the front of a garage beside the wall, a column), and tell nothing. Real
#                             second walls met 0.13-0.62 widths off; the garage front's marks, 1.2-34 (12-09)


def inside_corner(marks: dict, w: int, h: int) -> str | None:
    """The end ("left" or "right") of the photo's wall where the other wall marked there (marks.side_wall) comes
    forward, toward the camera -- an inside corner, a wing of the house, which no deck goes round; None when that
    wall runs back from the corner (the house's outside corner), or when its lines do not say.
    The wall's own lines say it: they meet at a vanishing point. Running back, the wall lies between the corner and
    that point; coming forward, it lies on the corner's other side, its lines opening toward the camera. Read from
    the picture alone, not from the solved camera (12-09: the back wall with a wing on its left, 11 readings of 11
    inside; the house seen past its right corner, 25 of 25 outside)."""
    side = marks.get("side_wall") or {}
    base_raw = marks.get("base_line") or (marks.get("existing_deck") or {}).get("surface_line")
    if side.get("end") not in ("left", "right") or not base_raw:
        return None
    try:
        a, b = _segments([base_raw], w, h)[0]
        lines = [(p, q) for p, q in _segments(side.get("lines"), w, h) if abs(q[0] - p[0]) > 0.3 * abs(q[1] - p[1])]
    except Exception:  # noqa: BLE001 -- marks the model wrote oddly tell nothing
        return None
    if len(lines) < 2:  # its uprights meet nowhere near
        return None
    v = vanishing_point(lines)
    if v is None or abs(v[2]) < 1e-12:
        return None
    left, right = (a, b) if a[0] <= b[0] else (b, a)
    corner_x = (left if side["end"] == "left" else right)[0]
    vp_x = v[0] / v[2]
    wall_x = float(np.mean([[p[0], q[0]] for p, q in lines]))
    beside = (wall_x - corner_x) * (1 if side["end"] == "right" else -1)  # > 0: off the wall, past that end
    if abs(vp_x - corner_x) > INSIDE_CORNER_MAX_VP * w or beside <= 0:  # lines drawn on the wall itself say nothing
        return None
    return side["end"] if (vp_x - corner_x) * (wall_x - corner_x) < 0 else None


def detect_lines(jpeg: bytes) -> np.ndarray:
    """Straight segments in the photo (OpenCV's line segment detector), as an (n, 2, 2) array of pixel end points."""
    import cv2

    gray = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
    lines = cv2.createLineSegmentDetector().detect(gray)[0]
    if lines is None:
        return np.zeros((0, 2, 2))
    segs = lines.reshape(-1, 2, 2).astype(float)
    keep = np.linalg.norm(segs[:, 1] - segs[:, 0], axis=1) > 0.02 * max(gray.shape)
    return segs[keep]


def _inside(poly: np.ndarray, pts: np.ndarray, grow: float) -> np.ndarray:
    import cv2

    centre = poly.mean(axis=0)
    poly = (centre + (poly - centre) * grow).astype(np.float32).reshape(-1, 1, 2)
    return np.array([cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0 for x, y in pts])


def _angle_err(segs: np.ndarray, vp: np.ndarray) -> np.ndarray:
    """Angle (degrees, 0-90) between each segment and the line from its middle to the vanishing point."""
    mid = segs.mean(axis=1)
    seg = segs[:, 1] - segs[:, 0]
    to_vp = vp[:2][None, :] - mid * vp[2]
    cross = np.abs(seg[:, 0] * to_vp[:, 1] - seg[:, 1] * to_vp[:, 0])
    dot = np.abs((seg * to_vp).sum(axis=1))
    return np.degrees(np.arctan2(cross, dot))


def snap(marks: dict, w: int, h: int, detected: np.ndarray, params, rounds=((4.0, 1.12), (2.5, 1.08), (1.5, 1.05))):
    """Replace the model's rough lines by the photo's own: detected segments inside the wall (or the side wall) that
    point at the vanishing point the current fit predicts, refit, repeat with a tighter tolerance."""
    base = _segments([marks.get("base_line") or (marks.get("existing_deck") or {}).get("surface_line")], w, h)[0]
    top = _segments([marks.get("top_line")], w, h)
    along_marks = _segments([marks.get("top_line")] + list(marks.get("horizontal_lines") or []), w, h) + [base]
    if top:
        tl, tr = sorted(top[0], key=lambda q: q[0])
    else:
        ys = [q[1] for sgm in along_marks for q in sgm]
        tl, tr = np.array([base[0][0], min(ys)]), np.array([base[1][0], min(ys)])
    bl, br = sorted(base, key=lambda q: q[0])
    wall_poly = np.array([bl, br, tr, tl])
    side = _segments((marks.get("side_wall") or {}).get("lines"), w, h)
    side_poly = None
    if side:
        import cv2

        pts = np.array([q for sgm in side for q in sgm], np.float32)
        side_poly = cv2.convexHull(pts).reshape(-1, 2).astype(float)
        if len(side_poly) < 3:
            side_poly = None
    mids = detected.mean(axis=1) if len(detected) else np.zeros((0, 2))
    in_wall = _inside(wall_poly, mids, 1.0) if len(detected) else np.zeros(0, bool)
    used = {}
    for tol, grow in rounds:
        yaw, pitch, roll, hfov = params
        f = w / 2 / math.tan(math.radians(hfov / 2))
        k = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1]])
        rot = _rotation(yaw, pitch, roll)
        in_wall = _inside(wall_poly, mids, grow) if len(detected) else in_wall
        in_side = _inside(side_poly, mids, grow) if side_poly is not None and len(detected) else np.zeros(len(detected), bool)
        fams, used = [], {}
        for name, d, region in (("along", (1, 0, 0), in_wall), ("vertical", (0, 1, 0), in_wall | in_side),
                                ("side", (0, 0, 1), in_side)):
            if not len(detected):
                break
            ok = region & (_angle_err(detected, k @ rot @ np.array(d, float)) < tol)
            segs = [(a, b) for a, b in detected[ok]]
            if name == "along":
                segs.append((bl, br))  # the ground line always counts
            if len(segs) >= 2:
                fams.append(_family(segs, d))
                used[name] = segs
        if not fams:
            break
        params, _ = fit_rotation(fams, w, h, init=params)
    return params, used


# ---------------------------------------------------------------- solve


def _rotation(yaw: float, pitch: float, roll: float) -> np.ndarray:
    """World (wall frame: x right, y up, z to the yard) → camera (x right, y down, z forward). yaw > 0 looks toward +x,
    pitch > 0 looks down, roll turns the image clockwise; all in degrees, 0/0/0 faces the wall straight on."""
    ys, ps = math.radians(yaw), math.radians(pitch)
    look = np.array([math.cos(ps) * math.sin(ys), -math.sin(ps), -math.cos(ps) * math.cos(ys)])
    right = np.cross(look, [0.0, 1.0, 0.0])
    right /= np.linalg.norm(right)
    down = np.cross(look, right)
    r = math.radians(roll)
    x = math.cos(r) * right + math.sin(r) * down
    y = -math.sin(r) * right + math.cos(r) * down
    return np.stack([x, y, look])


def _fit_cost(params, fams, w, h, prior_hfov):
    yaw, pitch, roll, hfov = params
    if not (5 <= hfov <= 120):
        return 1e9
    f = w / 2 / math.tan(math.radians(hfov / 2))
    k = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1]])
    rot = _rotation(yaw, pitch, roll)
    total = 0.0
    for d, (mid, seg, length) in fams:
        vp = k @ rot @ d
        to_vp = vp[:2][None, :] - mid * vp[2]
        cross = seg[:, 0] * to_vp[:, 1] - seg[:, 1] * to_vp[:, 0]
        sin = cross / (np.linalg.norm(seg, axis=1) * np.linalg.norm(to_vp, axis=1) + 1e-12)
        total += float((length * sin**2).sum() / length.sum())
    return total + 0.002 * ((hfov - prior_hfov) / 20) ** 2 + 0.0005 * (roll / 5) ** 2


def fit_rotation(fams, w, h, prior_hfov=DEFAULT_HFOV, init=None):
    """Turn, tilt, roll and field of view that best explain the marked lines' directions: a coarse grid, then a
    shrinking local search. Lines along the wall, up it and along the side wall each vote for their own direction."""
    best, best_cost = (list(init), _fit_cost(init, fams, w, h, prior_hfov)) if init else (None, 1e18)
    for yaw in (range(-85, 86, 5) if init is None else []):
        for pitch in range(-40, 41, 5):
            for hfov in range(35, 106, 10):
                c = _fit_cost((yaw, pitch, 0.0, hfov), fams, w, h, prior_hfov)
                if c < best_cost:
                    best, best_cost = [float(yaw), float(pitch), 0.0, float(hfov)], c
    step = [2.5, 2.5, 2.0, 5.0]
    while max(step) > 0.05:
        moved = False
        for i in range(4):
            for sgn in (1, -1):
                trial = list(best)
                trial[i] += sgn * step[i]
                c = _fit_cost(trial, fams, w, h, prior_hfov)
                if c < best_cost:
                    best, best_cost, moved = trial, c, True
        if not moved:
            step = [s / 2 for s in step]
    return best, best_cost


def _family(segments, d):
    a = np.array([s[0] for s in segments])
    b = np.array([s[1] for s in segments])
    seg = b - a
    return (np.array(d, float), ((a + b) / 2, seg, np.linalg.norm(seg, axis=1)))


def solve(marks: dict, w: int, h: int, detected: np.ndarray | None = None) -> dict:
    c = np.array([w / 2, h / 2])
    deck_hidden = marks.get("base_line") is None and (marks.get("existing_deck") or {}).get("surface_line")
    level_ft = 0.0  # height of the line the wall's ends are measured on
    if deck_hidden:
        base_raw = marks["existing_deck"]["surface_line"]
        level_ft = float(marks["existing_deck"].get("height_ft") or 0)
    else:
        base_raw = marks["base_line"]
    base = _segments([base_raw], w, h)[0]
    left, right = sorted(base, key=lambda p: p[0])
    along = _segments([marks.get("top_line")] + list(marks.get("horizontal_lines") or []), w, h) + [(left, right)]
    vertical = _segments(marks.get("vertical_lines"), w, h)
    side_lines = _segments((marks.get("side_wall") or {}).get("lines"), w, h)

    fams = [_family(along, (1, 0, 0))]
    if vertical:
        fams.append(_family(vertical, (0, 1, 0)))
    if side_lines:
        fams.append(_family(side_lines, (0, 0, 1)))
    params, cost = fit_rotation(fams, w, h)
    rough = list(params)
    used = {}
    if detected is not None and len(detected):
        params, used = snap(marks, w, h, detected, params)
        cost = _fit_cost(params, [_family(v, d) for v, d in ((used.get("along"), (1, 0, 0)),
                         (used.get("vertical"), (0, 1, 0)), (used.get("side"), (0, 0, 1))) if v], w, h, DEFAULT_HFOV)
    def geometry(params):
        yaw, pitch, roll, hfov = params
        focal = w / 2 / math.tan(math.radians(hfov / 2))
        rot = _rotation(yaw, pitch, roll)  # world → camera

        def ray(p):
            r = rot.T @ np.array([p[0] - c[0], p[1] - c[1], focal])
            return r / np.linalg.norm(r)

        # With the camera 1 unit above the measuring line: where the wall's ends stand (camera at the origin)
        def ground(p):
            r = ray(p)
            if r[1] >= -1e-6:
                raise ValueError("the wall's ground line is above the horizon")
            return r * (-1.0 / r[1])

        gl, gr = ground(left), ground(right)
        origin_z = (gl[2] + gr[2]) / 2  # the wall plane z (world axes are the wall's own after the fit)

        def on_wall(p):
            r = ray(p)
            if abs(r[2]) < 1e-9:
                return None
            t = origin_z / r[2]
            return r * t if t > 0 else None

        doors = []
        for door in marks.get("doors") or []:
            try:
                y0, x0, y1, x1 = [float(v) for v in door["box"]]
            except (KeyError, TypeError, ValueError):
                continue
            xm = (x0 + x1) / 2
            top, bottom = on_wall(_px([y0, xm], w, h)), on_wall(_px([y1, xm], w, h))
            if top is None or bottom is None or top[1] <= bottom[1]:
                continue
            doors.append({"type": door.get("type"), "scale": DOOR_FT.get(str(door.get("type")), 6.67) / (top[1] - bottom[1]),
                          "bottom": bottom})
        if doors:
            scale, scale_from = float(np.median([d["scale"] for d in doors])), f"{len(doors)} door(s)"
        else:
            scale, scale_from = CAMERA_FT - level_ft, "camera at 5 ft"

        origin = np.array([gl[0], -1.0, origin_z])  # left end, on the measuring line
        eye = (-origin) * scale
        eye[1] += level_ft  # from the measuring line down to the ground
        return {
            "size": [w, h],
            "focal_px": focal,
            "hfov_deg": hfov,
            "vfov_deg": math.degrees(2 * math.atan(h / 2 / focal)),
            "yaw_deg": yaw, "pitch_deg": pitch, "roll_deg": roll,
            "scale_from": scale_from,
            "measured_on": f"existing deck surface at {level_ft:.1f} ft" if deck_hidden else "ground",
            "camera_height_ft": float(eye[1]),
            "eye": eye.tolist(),
            "rotation": rot.tolist(),
            "wall_length_ft": float((gr[0] - gl[0]) * scale),
            "left_end": marks.get("left_end"),
            "right_end": marks.get("right_end"),
            "doors": [{"type": d["type"], "x_ft": float((d["bottom"][0] - gl[0]) * scale),
                       "sill_ft": float((d["bottom"][1] + 1.0) * scale + level_ft)} for d in doors],
        }

    # Lines barely fix the tilt of a camera facing the wall straight on; a weak pull toward a hand-held camera height
    # settles it there, while a tilt the lines do fix (a photo from a balcony) stays.
    fams_used = [_family(v, d) for v, d in ((used.get("along"), (1, 0, 0)), (used.get("vertical"), (0, 1, 0)),
                                            (used.get("side"), (0, 0, 1))) if v] or fams

    def total(q):
        try:
            height = geometry(q)["camera_height_ft"]
        except ValueError:
            return 1e9
        return _fit_cost(q, fams_used, w, h, DEFAULT_HFOV) + HEIGHT_WEIGHT * ((height - HAND_HELD_FT) / HEIGHT_SIGMA_FT) ** 2

    lines_only = list(params)
    best_cost = total(params)
    step = [1.0, 1.0, 0.5, 2.0]
    while max(step) > 0.05:
        moved = False
        for i in range(4):
            for sgn in (1, -1):
                trial = list(params)
                trial[i] += sgn * step[i]
                c2 = total(trial)
                if c2 < best_cost:
                    params, best_cost, moved = trial, c2, True
        if not moved:
            step = [v / 2 for v in step]
    out = geometry(params)
    out["inside_corner"] = inside_corner(marks, w, h)
    out.update({
        "fit_cost": _fit_cost(params, fams_used, w, h, DEFAULT_HFOV),
        "lines": {"along": len(along), "vertical": len(vertical), "side": len(side_lines)},
        "rough_fit": [round(v, 1) for v in rough],
        "lines_only_fit": [round(v, 1) for v in lines_only],
        "snapped": {k: len(v) for k, v in used.items()},
        "snapped_lines": {k: [[a.tolist(), b.tolist()] for a, b in v] for k, v in used.items()},
    })
    return out


def project(cam: dict, pts) -> np.ndarray:
    """Wall-frame points (feet) → pixels; NaN for points behind the camera."""
    rot = np.array(cam["rotation"])
    eye = np.array(cam["eye"])
    w, h = cam["size"]
    out = []
    for p in pts:
        q = rot @ (np.asarray(p, float) - eye)
        out.append([np.nan, np.nan] if q[2] <= 1e-6 else [w / 2 + cam["focal_px"] * q[0] / q[2], h / 2 + cam["focal_px"] * q[1] / q[2]])
    return np.array(out)


# ---------------------------------------------------------------- the deck on that wall


def place(deck: dict, cam: dict, wall: dict | None = None) -> dict:
    """Where the deck goes along the photo's wall: the design's distance from the wall's end (wall = the engine's
    exported wall run {a, b} in the outline frame), measured from a visible corner; else centred on the doors or wall."""
    from .describe import Frame

    f = Frame(deck)
    xs = [p[0] for p in f.points]
    width = max(xs) - min(xs)
    photo_len = cam["wall_length_ft"]
    how = "centred on the wall"
    left = (photo_len - width) / 2
    if wall:
        ends = sorted(f._x(p) - f.x0 for p in (wall["a"], wall["b"]))
        from_left, from_right = -ends[0], ends[1] - width  # design gaps between the deck and each wall end
        # A deck that runs on past an end of its house wall goes round the house's corner there (or past the
        # house): it is lined up with that corner in the photo whatever the photo's wall length, and what lies past
        # the corner is beside the house, out of the picture or behind it -- the photo is the truth (the user, 11-27:
        # a deck round the right corner of a 24 ft wall, put on a 22 ft wall, had been pushed onto the wall whole,
        # its wing standing inside the house).
        # wall["wraps"] (freestanding.notch_walls): the wall is one edge of an L's inner corner, so the end the deck
        # runs past is the house's corner by the design itself -- where the reading calls that end of the photo's
        # wall cut by the frame, the corner is taken at the cut and what lies past it is out of the picture.
        past = [(gap, side) for gap, side in ((from_left, "left"), (from_right, "right"))
                if gap < -PAST_CORNER_FT and (cam.get(f"{side}_end") == "corner" or wall.get("wraps"))
                and side != cam.get("inside_corner")]  # a wing of the house stands there (inside_corner)
        if past:
            gap, side = min(past)
            left = from_left if side == "left" else photo_len - width - from_right
            return {"x_ft": left, "width_ft": width, "how": f"past the house's {side} corner, as designed",
                    "past_corner": side}
        if cam.get("left_end") == "corner":
            left, how = from_left, "design distance from the left corner"
        elif cam.get("right_end") == "corner":
            left, how = photo_len - width - from_right, "design distance from the right corner"
        if cam.get("left_end") == "corner" or cam.get("right_end") == "corner":
            # Kept on the wall only at its visible corners: where the wall runs out of the picture it goes on past
            # the frame, and so may the deck (the user, 11-29: the right corner out of the photo, a deck the design
            # puts 12.6 ft from the left corner had been pulled back to 1.5 ft to fit the wall's visible 21.6 ft,
            # showing all of it rather than only its left part).
            lo = 0.0 if cam.get("left_end") == "corner" else -math.inf
            hi = photo_len - width if cam.get("right_end") == "corner" else math.inf
            if lo <= hi:
                x = float(min(max(left, lo), hi))
                if abs(x - left) > 0.1:
                    how += ", shifted to stay on the wall"
                out = {"x_ft": x, "width_ft": width, "how": how}
                off = [side for side, past in (("left", x < -0.1), ("right", x + width > photo_len + 0.1)) if past]
                if off:  # it runs on out of the picture with the wall: the photo shows only its part on this side
                    out["past_frame"] = off[0]
                return out
    if width <= photo_len:
        return {"x_ft": max(0.0, min(left, photo_len - width)), "width_ft": width, "how": how}
    # Wider than the photo's wall (a 20 ft deck on the 11 ft entry wall of a house front): the deck runs past the
    # wall's ends rather than being refused (the user, 11-25), flush with one end or centred, whichever shows most of it.
    spots = {"wider than the wall: flush with its left end": 0.0,
             "wider than the wall: centred on it": (photo_len - width) / 2,
             "wider than the wall: flush with its right end": photo_len - width}
    if "rotation" not in cam:
        return {"x_ft": spots["wider than the wall: centred on it"], "width_ft": width,
                "how": "wider than the wall: centred on it"}
    shown = {k: in_frame(deck, cam, {"x_ft": x, "width_ft": width})
             for k, x in spots.items()}
    best = max(spots, key=lambda k: (round(shown[k], 2), k.endswith("centred on it")))
    return {"x_ft": spots[best], "width_ft": width, "how": best}


def _runs_past(deck: dict, wall: dict) -> list[str]:
    """The ends ("left", "right") of its house wall the deck runs on past by the design (place's test)."""
    from .describe import Frame

    f = Frame(deck)
    xs = [p[0] for p in f.points]
    ends = sorted(f._x(p) - f.x0 for p in (wall["a"], wall["b"]))
    gaps = {"left": -ends[0], "right": ends[1] - (max(xs) - min(xs))}
    return [side for side, gap in gaps.items() if gap < -PAST_CORNER_FT]


SIDE_WALL_BONUS = 2.0  # the photo shows the other wall at the corner the deck goes round
SIDE_WALL_MIN_LINE = 200  # its longest marked line, in the marks' 0-1000 units: real side walls gave 255-321 (11-30);
#                           ones the model made up out of a porch roof or an entry recess at most 126
IN_FRAME_WEIGHT = 0.1  # how much of the deck shows breaks ties only: the near corner always shows more
MAIN_WALL_BONUS = 0.5  # the longest house wall unless the photo says otherwise (what was assumed before 11-30)


def choose_wall(deck: dict, cam: dict, walls: list[dict], default: dict | None, side_wall: dict | None = None):
    """Which of the design's house walls the photo's wall is, for a deck on two or more of them (a deck round a
    corner can be photographed from either side; the canvas has no left or right shape to tell). Each wall with a run
    is tried as the photo's: the deck placed by it (place), then scored by the photo's evidence -- the other wall seen
    at the corner the deck goes round (marks.side_wall, when its lines are long enough to be a wall and it runs back
    from the corner: one that comes forward is a wing, inside_corner, and a deck past that end is ruled out), else the longest
    house wall, as before; how much of the deck the picture shows breaks ties; problems (fit_problems) rule a wall out.
    The photo wall's length is no evidence: the model often marks a section of the house (its entry), and a design
    wall twice as long flipped a placement the user had liked (11-30). Returns (the deck with that wall as its
    main_edge, the placement, a row per wall tried)."""
    from .describe import _edge_no

    house = {_edge_no(e) for e in (deck.get("ledger") or []) + (deck.get("house") or [])}
    tried = [w for w in walls if w.get("edge") in house]
    if len(tried) < 2:
        return deck, place(deck, cam, default), []
    side_lines = [math.dist(*ln) for ln in (side_wall or {}).get("lines") or [] if len(ln) == 2]
    side_wall_end = (side_wall or {}).get("end") if max(side_lines, default=0) >= SIDE_WALL_MIN_LINE else None
    rows = []
    for w in tried:
        d = {**deck, "main_edge": w["edge"]}
        pl = place(d, cam, w)
        score, why = 0.0, []
        if side_wall_end and pl.get("past_corner") == side_wall_end and side_wall_end != cam.get("inside_corner"):
            score += SIDE_WALL_BONUS
            why.append(f"side wall seen at its {side_wall_end} corner")
        share = in_frame(d, cam, pl)
        score += IN_FRAME_WEIGHT * share
        if default is not None and w["edge"] == default.get("edge"):
            score += MAIN_WALL_BONUS
        problems = fit_problems(d, cam, pl)
        inside = cam.get("inside_corner")
        if inside and inside in _runs_past(d, w):  # by the design it goes on past that end, where the wing stands
            problems = problems + [f"the deck would run into the house's wing at the wall's {inside} end"]
        rows.append({"edge": w["edge"], "score": round(score, 3), "in_frame": round(share, 2), "how": pl["how"],
                     "why": why, "problems": problems, "_deck": d, "_placement": pl})
    best = max(rows, key=lambda r: (not r["problems"], r["score"]))
    for r in rows:
        r["chosen"] = r is best
    return best["_deck"], best["_placement"], [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]


# ---------------------------------------------------------------- several readings of one photo

GUESSED_SCALE_COST = 1.0  # a camera scaled by its assumed 5 ft height, not a door, counts as this far off the others:
#                           on the garage photo (11-30) 4 of 19 readings had no door on their wall and came out 2-3x
#                           too near or too far (the deck drawn twice its size), the 14 scaled by the door agreed


def camera_gap(a: dict, b: dict, centre) -> float:
    """How differently two engine cameras (outline feet) show the deck: the eyes' distance over their mean distance
    from the deck's centre, plus the angle between where they look (radians), plus the ratio of their fields of view."""
    ea, eb = np.array(a["eye"], float), np.array(b["eye"], float)
    c = np.array([centre[0], centre[1], 0.0])
    reach = (np.linalg.norm(ea - c) + np.linalg.norm(eb - c)) / 2
    la, lb = np.array(a["target"], float) - ea, np.array(b["target"], float) - eb
    cos = float(la @ lb / (np.linalg.norm(la) * np.linalg.norm(lb)))
    return (float(np.linalg.norm(ea - eb)) / max(reach, 1.0) + math.acos(max(-1.0, min(1.0, cos)))
            + abs(math.log(float(a["fovDeg"]) / float(b["fovDeg"]))))


def agreed_reading(readings: list[dict], centre) -> int:
    """Of several readings of one photo (each {cam, engine}), the index of the one the others agree with most: the
    least summed camera_gap to the rest, a camera scaled by the assumed height rather than a door counted as
    GUESSED_SCALE_COST further off. The image model marks a photo differently from call to call (the same garage
    photo, 11-30: its wall 6.9-18.9 ft long, a side wall seen at one end, the other or neither); one reading is a draw,
    the one most agree with is what the photo shows."""
    def cost(i):
        r = readings[i]
        guessed = 0.0 if "door" in str(r["cam"].get("scale_from")) else GUESSED_SCALE_COST
        return sum(camera_gap(r["engine"], o["engine"], centre) for o in readings if o is not r) + guessed
    return min(range(len(readings)), key=cost)


def in_frame(deck: dict, cam: dict, placement: dict) -> float:
    """The share of the deck's floor that falls inside the picture."""
    import cv2

    outline, _ = deck_points(deck, placement)
    poly = np.array([(x, z) for x, _, z in outline], np.float32)
    x0, z0 = poly.min(axis=0)
    x1, z1 = poly.max(axis=0)
    floor_y = deck["height_in"] / 12
    pts = [(x, floor_y, z) for x in np.linspace(x0, x1, 40) for z in np.linspace(z0, z1, 40)
           if cv2.pointPolygonTest(poly.reshape(-1, 1, 2), (float(x), float(z)), False) >= 0]
    if not pts:
        return 0.0
    px = project(cam, pts)
    w, h = cam["size"]
    ok = ~np.isnan(px).any(axis=1)
    return float((ok & (px[:, 0] >= 0) & (px[:, 0] < w) & (px[:, 1] >= 0) & (px[:, 1] < h)).mean())


MIN_IN_FRAME = 0.5  # of the deck's floor; less, and the picture shows a corner of it rather than the deck
MIN_IN_FRAME_PAST_CORNER = 0.2  # a deck lined up with a corner it runs past, or running out of the picture with the wall:
#                                  the photo decides how much of it shows
PAST_CORNER_FT = 1.0  # how far a deck must run past its house wall's end to count as going past the corner (the
#                       engine's wall runs stop ~0.4 ft short of a deck flush with the house's corner)
MIN_SPAN = 0.15  # of the picture's width the deck must take: solved cameras span 0.33-0.87; a broken one (the camera
#                  58,000 ft away, the wall 1514 ft long: front photo, live 11-25) shrinks the deck to a dot


def fit_problems(deck: dict, cam: dict, placement: dict) -> list[str]:
    """Why this photo cannot show this deck (empty when it can): most of its floor would fall out of the picture, or
    it would shrink to a dot (a broken camera). A deck wider than its wall is let run past the wall's ends (place); one
    lined up with a house corner it runs past may show less of itself, the rest being past the corner."""
    problems = []
    outline, _ = deck_points(deck, placement)
    span_px = project(cam, list(outline) + [(x, 0.0, z) for x, _, z in outline])
    if not np.isnan(span_px).any():
        w = cam["size"][0]
        span = float(np.ptp(np.clip(span_px[:, 0], 0, w))) / w
        if span < MIN_SPAN:
            problems.append(f"the deck would take only {span:.0%} of the picture's width (the camera is likely wrong: "
                            f"the wall came out {cam['wall_length_ft']:.0f} ft long)")
    share = in_frame(deck, cam, placement)
    if share < (MIN_IN_FRAME_PAST_CORNER if placement.get("past_corner") or placement.get("past_frame") else MIN_IN_FRAME):
        problems.append(f"only {share:.0%} of the deck is in the picture")
    return problems


def ground_camera(size, spec: dict) -> dict:
    """The camera for a deck standing on open ground in a photo with no house wall to measure: built from numbers (the
    ground's vanishing line, the camera's height above the ground, the field of view) and not solved from a wall's
    lines. What the rest of this module calls the wall's frame is here a line on the ground through `spot`: x along
    it, y up, z toward the camera's side; the deck's back edge lies on it, the deck reaching toward the camera
    (place(deck, cam, None) centres the deck on the spot). No model is asked anything.
    spec (tuning/freestanding.ground_spec makes one): {"hfov_deg", "horizon": [left, right] (the ground's vanishing
    line: its height at the picture's left and right edges, per mille of the picture's height), "camera_height_ft"
    (above that ground), "spot": [x, y] (per mille of the width and the height: where the middle of the deck's back
    edge stands on the ground), "yaw_deg" (0: that edge runs across the view; > 0: the camera looks toward its right
    end), "wall_length_ft" (the line's length), "camera_from" (where the line and the height come from)}.
    Raises ValueError when the spot is not on the ground (it is above the vanishing line)."""
    w, h = size
    hfov = float(spec.get("hfov_deg") or DEFAULT_HFOV)
    focal = w / 2 / math.tan(math.radians(hfov / 2))
    yl, yr = (float(v) * h / 1000 for v in spec["horizon"])
    roll = -math.degrees(math.atan2(yr - yl, w))  # _rotation: the eye-level line runs at slope -tan(roll) ...
    pitch = math.degrees(math.atan((h / 2 - (yl + yr) / 2) * math.cos(math.radians(roll)) / focal))  # ... f tan(pitch) / cos(roll) above the centre
    yaw = float(spec.get("yaw_deg") or 0.0)
    height = float(spec.get("camera_height_ft") or CAMERA_FT)
    length = float(spec.get("wall_length_ft") or 40.0)
    rot = _rotation(yaw, pitch, roll)
    sx, sy = float(spec["spot"][0]) * w / 1000, float(spec["spot"][1]) * h / 1000
    ray = rot.T @ np.array([sx - w / 2, sy - h / 2, focal])
    if ray[1] >= -1e-6:
        raise ValueError("the deck's spot is not on the ground: it is above the ground's vanishing line")
    spot = ray * (-height / ray[1])  # from the camera to the spot on the ground
    return {
        "size": [w, h], "focal_px": focal, "hfov_deg": hfov, "vfov_deg": math.degrees(2 * math.atan(h / 2 / focal)),
        "yaw_deg": yaw, "pitch_deg": pitch, "roll_deg": roll,
        "scale_from": f"the camera's height, from {spec.get('camera_from') or 'the numbers given'}",
        "measured_on": "ground",
        "camera_height_ft": height, "eye": [float(length / 2 - spot[0]), height, float(-spot[2])],
        "rotation": rot.tolist(), "wall_length_ft": length, "left_end": None, "right_end": None, "doors": [],
        "fit_cost": 0.0, "spot_distance_ft": float(math.hypot(spot[0], spot[2])), "ground_spec": spec,
    }


def deck_points(deck: dict, placement: dict):
    """The deck's outline and stairs footprint in the wall frame, at floor height (for overlays)."""
    from .describe import Frame

    f = Frame(deck)
    y = deck["height_in"] / 12
    outline = [(x + placement["x_ft"], y, z) for x, z in f.points]
    stairs = []
    for s in deck.get("stairs", []):
        pts = deck["outline"]
        a, b = pts[s["edge"]], pts[(s["edge"] + 1) % len(pts)]
        n = math.dist(a, b)
        p0 = f.map((a[0] + (b[0] - a[0]) * s["from"] / n, a[1] + (b[1] - a[1]) * s["from"] / n))
        p1 = f.map((a[0] + (b[0] - a[0]) * (s["from"] + s["width"]) / n, a[1] + (b[1] - a[1]) * (s["from"] + s["width"]) / n))
        ex, ez = (p1[0] - p0[0]) / s["width"], (p1[1] - p0[1]) / s["width"]
        ox, oz = ez, -ex  # outward of a counter-clockwise edge in the wall frame (x right, z to the yard)
        cx, cz = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
        cx0, cz0 = [(sum(q[i] for q in f.points) / len(f.points)) for i in (0, 1)]
        if (cx - cx0) * ox + (cz - cz0) * oz < 0:
            ox, oz = -ox, -oz
        run = s["risers"] * 0.83
        X = placement["x_ft"]
        stairs.append([(p0[0] + X, y, p0[1]), (p1[0] + X, y, p1[1]),
                       (p1[0] + ox * run + X, 0, p1[1] + oz * run), (p0[0] + ox * run + X, 0, p0[1] + oz * run)])
    return outline, stairs


def _side(x: float, w: int) -> str:
    return "left" if x < w / 3 else "right" if x > 2 * w / 3 else "middle"


IN_VIEW_STAIRS = "The deck has only the stairs shown in image 1; add no other stairs or steps."


def stairs_note(deck: dict, cam: dict, placement: dict) -> str:
    """Where the design's stairs are in the picture, for the prompt: a model shown only the stub of a flight that runs
    out of the frame adds stairs of its own where it thinks they belong (round r25 / the live angled photo)."""
    _, stairs = deck_points(deck, placement)
    if not stairs:
        return "The deck has no stairs: add no stairs or steps anywhere."
    w, h = cam["size"]

    def inside(p) -> bool:
        return not np.isnan(p).any() and 0 <= p[0] < w and 0 <= p[1] < h

    flights = []  # each as a predicate: "<verb> ..."
    for s in stairs:
        top, foot = project(cam, s[:2]), project(cam, s[2:])
        if all(inside(p) for p in [*top, *foot]):
            flights.append(f"come down at the {_side(float(np.mean(top[:, 0])), w)} of the picture, as image 1 shows")
            continue
        out = np.nanmean(foot if not np.isnan(foot).all() else top, axis=0)
        edge = "left" if out[0] < 0 else "right" if out[0] >= w else "bottom" if out[1] >= h else "top"
        if any(inside(p) for p in top):
            flights.append(f"start at the {_side(float(np.nanmean(top[:, 0])), w)} of the picture and run down out of it "
                           f"past its {edge} edge, so only their top is in view")
        else:
            flights.append(f"are out of the picture, past its {edge} edge")
    if all(f.startswith("come down") for f in flights):
        # every flight in view: the plain line (v10c / v10e); naming where they are made the front photo redrawn (r28)
        return IN_VIEW_STAIRS
    if len(flights) == 1:
        said = "The deck's only stairs " + flights[0]
    else:
        said = f"The deck has {len(flights)} flights of stairs: " + "; ".join(
            f"flight {i + 1} " + f.replace("come down", "comes down").replace("start at", "starts at")
            .replace(" run down", " runs down").replace("are out", "is out").replace("their top", "its top")
            for i, f in enumerate(flights))
    return said + (". There are no other stairs or steps: add none anywhere, not even below a door or at the deck's "
                   "other edges.")


def engine_camera(deck: dict, cam: dict, placement: dict) -> dict:
    """The solved camera in the engine's deck frame (outline feet, z up) for AR_Web_RenderDeckPhotoDiagram."""
    from .describe import Frame

    f = Frame(deck)
    rot = np.array(cam["rotation"])  # wall → camera
    look = rot.T @ [0, 0, 1]
    up = rot.T @ [0, -1, 0]

    def to_outline(p, point=True):
        x, y, z = p
        if point:
            x, z = x - placement["x_ft"] + f.x0, z + f.z0
        return [x * f.right[0] + z * f.out[0], x * f.right[1] + z * f.out[1], y]

    eye = np.array(cam["eye"])
    return {"projection": "perspective", "eye": to_outline(eye), "target": to_outline(eye + look * 20),
            "up": to_outline(up, point=False), "fovDeg": cam["vfov_deg"]}


SUN_SIDES = {  # toward the sun, across and into the picture (x right, z away from the camera)
    "left": (-1, 0), "right": (1, 0), "camera": (0, -1), "house": (0, 1), "camera-left": (-1, -1),
    "camera-right": (1, -1), "house-left": (-1, 1), "house-right": (1, 1), "overhead": (0, -1), "none": (0, -1)}
SUN_HEIGHT_DEG = {"low": 20, "middle": 40, "high": 65}
SUN_SHARE = {"hard": 1.0, "soft": 0.8, "none": 0.6}  # of the 3D view's sun: at 0.45 and 0.15 a deck under soft
#                                                       light lost its shading and its shadow and read as a cut-out
#                                                       (blind judges, 11-30); the light's direction does the work


def voted_light(lights: list) -> dict | None:
    """Of several readings' lights, each part as most of them saw it (the same photo read once as lit from the
    camera's left, once from its right, 11-30); None without any."""
    from collections import Counter

    lights = [l for l in lights if isinstance(l, dict)]
    if not lights:
        return None
    vote = lambda key: Counter(str(l.get(key)) for l in lights if l.get(key) is not None).most_common(1)
    return {key: (vote(key)[0][0] if vote(key) else None) for key in ("sun", "height", "shadows")}


def sun_light(deck: dict, cam: dict, marks: dict) -> dict | None:
    """The photo's sun for the 3D view to draw the deck in (AR_Web_RenderDeckPhotoDiagram's sun and sunShare): toward
    it in the deck's outline frame (as engine_camera), and its share of the view's own sun; None when the marks give
    no light. The view's sun otherwise stands where it always does, and the deck's shading and shadows then disagree
    with the photo's, which reads as pasted on (blind judges, 11-30)."""
    from .describe import Frame

    light = marks.get("light") if isinstance(marks.get("light"), dict) else None
    side = str((light or {}).get("sun", "")).lower()
    if side not in SUN_SIDES:
        return None
    rot = np.array(cam["rotation"])  # wall → camera
    across, into = rot.T @ [1.0, 0, 0], rot.T @ [0, 0, 1.0]
    across[1] = into[1] = 0
    a, b = SUN_SIDES[side]
    flat = a * across / np.linalg.norm(across) + b * into / np.linalg.norm(into)
    flat /= np.linalg.norm(flat)
    up = math.radians(80 if side in ("overhead", "none") else SUN_HEIGHT_DEG.get(str(light.get("height")), 40))
    toward = flat * math.cos(up) + np.array([0.0, 1.0, 0.0]) * math.sin(up)  # wall frame: y up
    f = Frame(deck)
    x, y, z = toward
    sun = [x * f.right[0] + z * f.out[0], x * f.right[1] + z * f.out[1], y]
    shadows = "none" if side == "none" else str(light.get("shadows", "hard"))
    return {"sun": [round(float(v), 4) for v in sun], "sunShare": SUN_SHARE.get(shadows, 1.0), "from": side,
            "height": light.get("height"), "shadows": shadows}


DETAIL_SIDE = 2048  # the long side of the deck's close-up: the 3D view draws at most 2048 (kMaxDiagramSide)
DETAIL_MARGIN = 0.06  # around the deck in its close-up


def detail_camera(deck: dict, cam: dict, placement: dict) -> dict | None:
    """The deck close up as the photo sees it, for the image model to see its parts: from the photo's own eye (the
    same faces of the deck show, the same parts hide each other), turned to the deck and narrowed to it, as much of it
    as the photo shows. {camera (engine frame, as engine_camera), width, height}, the long side DETAIL_SIDE; None when
    the deck is not in the picture."""
    outline, stairs = deck_points(deck, placement)
    floor = deck["height_in"] / 12
    tall = max([r.get("height_in", 36) for r in deck.get("railing") or []] +
               [f.get("height_in", 0) + f.get("base_in", 0) for f in deck.get("furniture") or []] + [36]) / 12
    pts = ([(x, 0.0, z) for x, _, z in outline] + [(x, floor + tall + 0.3, z) for x, _, z in outline]
           + [p for s in stairs for p in s])
    px = project(cam, pts)
    px = px[~np.isnan(px).any(axis=1)]
    w, h = cam["size"]
    if not len(px):
        return None
    u0, v0 = np.clip(px.min(axis=0), 0, [w, h])
    u1, v1 = np.clip(px.max(axis=0), 0, [w, h])
    if u1 - u0 < 2 or v1 - v0 < 2:
        return None
    f = cam["focal_px"]
    ray = lambda u, v: np.array([(u - w / 2) / f, (v - h / 2) / f, 1.0])  # old camera frame: x right, y down, z ahead
    corners = [ray(u, v) for u in (u0, u1) for v in (v0, v1)]
    ahead = ray((u0 + u1) / 2, (v0 + v1) / 2)
    ahead /= np.linalg.norm(ahead)
    def frame(ahead):
        down = np.array([0.0, 1.0, 0.0]) - ahead * ahead[1]  # the photo's down, square to the new view
        down /= np.linalg.norm(down)
        right = np.cross(down, ahead)  # x right, y down, z ahead, as the photo's camera frame
        return right, down, [c @ right / (c @ ahead) for c in corners], [c @ down / (c @ ahead) for c in corners]

    for _ in range(4):  # turn to the middle of the corners as the turned camera sees them
        right, down, xs, ys = frame(ahead)
        mid = ahead + right * (max(xs) + min(xs)) / 2 + down * (max(ys) + min(ys)) / 2
        ahead = mid / np.linalg.norm(mid)
    right, down, xs, ys = frame(ahead)
    half_x = max(abs(x) for x in xs) * (1 + DETAIL_MARGIN)
    half_y = max(abs(y) for y in ys) * (1 + DETAIL_MARGIN)
    aspect = half_x / half_y
    width, height = ((DETAIL_SIDE, max(1, round(DETAIL_SIDE / aspect))) if aspect >= 1
                     else (max(1, round(DETAIL_SIDE * aspect)), DETAIL_SIDE))
    half_y = half_x / (width / height)  # the frame's own aspect after rounding
    turn = np.array([right, down, ahead])  # the photo's camera frame → the turned one
    turned = {**cam, "rotation": (turn @ np.array(cam["rotation"])).tolist(),
              "vfov_deg": math.degrees(2 * math.atan(half_y))}
    return {"camera": engine_camera(deck, turned, placement), "width": int(width), "height": int(height)}


# ---------------------------------------------------------------- overlay


def overlay(photo: bytes, marks: dict, cam: dict, deck: dict | None = None, placement: dict | None = None) -> bytes:
    im = Image.open(io.BytesIO(photo)).convert("RGB")
    w, h = im.size
    d = ImageDraw.Draw(im)
    lw = max(2, w // 400)
    for seg in [marks["base_line"]] + list(marks.get("horizontal_lines") or []) + [marks.get("top_line")]:
        for a, b in _segments([seg], w, h):
            d.line([tuple(a), tuple(b)], fill=(0, 200, 255), width=lw)
    for a, b in _segments(marks.get("vertical_lines"), w, h):
        d.line([tuple(a), tuple(b)], fill=(255, 200, 0), width=lw)
    for a, b in _segments((marks.get("side_wall") or {}).get("lines"), w, h):
        d.line([tuple(a), tuple(b)], fill=(120, 255, 120), width=lw)
    colours = {"along": (0, 120, 255), "vertical": (255, 140, 0), "side": (0, 170, 0)}
    for name, segs in (cam.get("snapped_lines") or {}).items():
        for a, b in segs:
            d.line([tuple(a), tuple(b)], fill=colours[name], width=lw + 1)
    # A 1 ft grid on the ground in front of the wall, and the wall's ground line, from the solved camera
    L = cam["wall_length_ft"]
    for x in np.arange(0, L + 0.01, 2):
        p = project(cam, [(x, 0, 0), (x, 0, 16)])
        if not np.isnan(p).any():
            d.line([tuple(p[0]), tuple(p[1])], fill=(255, 255, 255), width=1)
    for z in range(0, 17, 2):
        p = project(cam, [(0, 0, z), (L, 0, z)])
        if not np.isnan(p).any():
            d.line([tuple(p[0]), tuple(p[1])], fill=(255, 255, 255), width=1)
    p = project(cam, [(0, 0, 0), (L, 0, 0), (L, 8, 0), (0, 8, 0)])
    if not np.isnan(p).any():
        d.line([tuple(q) for q in p] + [tuple(p[0])], fill=(255, 60, 60), width=lw)
    if deck and placement:
        outline, stairs = deck_points(deck, placement)
        for poly in [outline] + stairs:
            q = project(cam, poly)
            if not np.isnan(q).any():
                d.line([tuple(x) for x in q] + [tuple(q[0])], fill=(255, 0, 255), width=lw * 2)
            ground_poly = project(cam, [(x, 0, z) for x, _, z in poly])
            if not np.isnan(ground_poly).any():
                d.line([tuple(x) for x in ground_poly] + [tuple(ground_poly[0])], fill=(160, 0, 160), width=lw)
    text = (f"hfov {cam['hfov_deg']:.0f}  yaw {cam['yaw_deg']:.0f}  pitch {cam['pitch_deg']:.0f}  roll {cam['roll_deg']:.1f}  "
            f"cam {cam['camera_height_ft']:.1f} ft ({cam['scale_from']})  wall {cam['wall_length_ft']:.1f} ft")
    d.rectangle([0, 0, w, 14 + w // 70], fill=(0, 0, 0))
    d.text((6, 4), text, fill=(255, 255, 255))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("photos", nargs="+")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--no-snap", action="store_true", help="use only the model's lines, not the photo's detected ones")
    ap.add_argument("--wall", default=None, help="JSON file with the engine's exported wall run {a, b}")
    args = ap.parse_args()
    deck = json.loads((HERE / "deck.json").read_text())
    wall = json.loads(Path(args.wall).read_text()) if args.wall else None
    out_dir = HERE / "out" / "camera"
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    for name in args.photos:
        from .inputs import prep_like_canvas

        jpeg = prep_like_canvas((HERE / "photos" / f"{name}.jpg").read_bytes(), 2048, 92)
        w, h = Image.open(io.BytesIO(jpeg)).size
        marks = analyze(name, jpeg, args.refresh)
        cam = solve(marks, w, h, None if args.no_snap else detect_lines(jpeg))
        placement = place(deck, cam, wall)
        cam["placement"] = placement
        cam["engine"] = engine_camera(deck, cam, placement)
        results[name] = cam
        (out_dir / f"{name}.jpg").write_bytes(overlay(jpeg, marks, cam, deck, placement))
        print(name, json.dumps({k: (round(v, 2) if isinstance(v, float) else v) for k, v in cam.items()
                                if k not in ("rotation", "snapped_lines", "engine")}, default=str))
    path = out_dir / "cameras.json"
    merged = json.loads(path.read_text()) if path.exists() else {}
    merged.update(results)
    path.write_text(json.dumps(merged, indent=1))


if __name__ == "__main__":
    main()
