"""A wider photo for a deck the photo does not hold (12-09): between the photo's camera being found and the 3D view
drawing the deck from it.

  frame(deck, cam, placement, wall)  the camera the deck is whole in: the photo's own camera with a larger frame, and,
                                     when part of the deck stands beside or behind the camera, stepped straight back
  canvas(photo, cam, new)            the photo as that camera sees it, on the larger frame, grey where it shows nothing
  fill(canvas)                       the image model paints the grey (one call)
  restore(answer, canvas, known)     is the photo still where the canvas has it? then the photo itself is put back

The camera is never turned, raised or zoomed: the house keeps the directions its lines run in, which the deck is drawn
by, and a camera turned toward the deck had to be solved again from a picture the model made (the user, 12-09). Stepped
back, the photo is carried to the new place by the two planes the camera was solved on, the ground and the wall.
"""
from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image

from . import camera, multideck, providers

MODEL = "gemini-nano-banana-3"  # 6 photos of 6 kept the photo within 1 px; gemini-3.1-flash-image redrew one whole,
#                                 the house at 0.73 of its size (12-09)
IMAGE_SIZE = "2K"
MARGIN = 0.06  # of the photo's longer side, left round the deck
RAIL_FT = 3.5  # the railing's top above the floor, with room
MAX_GROW = 1.6  # the frame at most this many times the photo, each way, before the camera steps back farther
BACK_STEP_FT, BACK_MAX_FT = 0.5, 120.0
MIN_DEPTH_FT = 0.5  # every point of the deck at least this far in front of the camera
LONG_EDGE = 2048  # of the frame; also the longest side the 3D view draws
SAME_FRAME = 0.02  # a frame this little larger than the photo is the photo: nothing to paint
GREY = (128, 128, 128)
RATIOS = [(1, 1), (2, 3), (3, 2), (3, 4), (4, 3), (4, 5), (5, 4), (9, 16), (16, 9), (21, 9)]  # providers.GEMINI_RATIOS
ALIGNED = {"scale": 0.015, "turn_deg": 0.5, "shift": 0.006, "inliers": 40}  # the answer against its canvas
PROMPT_NAME = "deck-expand-v9"  # as the records name PROMPT
PROMPT = (camera.HERE / "prompts" / f"{PROMPT_NAME}.txt").read_text()  # the file is the prompt, to the character


class NotAligned(RuntimeError):
    """The model's wider picture does not have the photo where the canvas had it."""


def _key_points(deck: dict, placement: dict) -> np.ndarray:
    """What must show: the floor's corners, the railing's top above them, their feet on the ground, the stairs."""
    outline, stairs = camera.deck_points(deck, placement)
    fl = np.array(outline, float)
    pts = [*fl, *(fl + [0, RAIL_FT, 0]), *(fl * [1, 0, 1]), *(np.array(p, float) for s in stairs for p in s)]
    pts += [np.array(p, float) for p in multideck.key_points(deck, placement, RAIL_FT)]  # the drawing's other decks
    return np.array(pts)


def _proj(rot: np.ndarray, eye: np.ndarray, pts: np.ndarray, f: float) -> tuple[np.ndarray, np.ndarray]:
    q = (rot @ (np.asarray(pts, float) - eye).T).T
    with np.errstate(divide="ignore", invalid="ignore"):
        return f * q[:, :2] / q[:, 2:3], q[:, 2]


def frame(deck: dict, cam: dict, placement: dict, wall: bool = True) -> dict | None:
    """The camera the whole deck shows in, or None when the photo's own frame holds it already.
    {cam, back_ft, size, centre, draw_size, crop, scale}: cam is the photo's with its eye stepped back_ft back, its
    size the new frame's and "centre" its axis in that frame (the photo is not centred in it); the 3D view draws
    draw_size, a frame centred on the axis that holds the new one (never over LONG_EDGE), and crop [x, y, w, h] cuts
    the new frame out of that picture once it is brought to the frame's scale (crop[4] = the factor).
    wall=False: a deck on open ground, solved with no wall: the frame only grows, the camera does not step back
    (there is no wall plane to carry the photo by)."""
    w0, h0 = cam["size"]
    f = float(cam["focal_px"])
    rot, eye0 = np.array(cam["rotation"], float), np.array(cam["eye"], float)
    fwd = rot.T @ [0, 0, 1]
    level = np.array([fwd[0], 0, fwd[2]])
    level /= np.linalg.norm(level)
    key = _key_points(deck, placement)
    pad = MARGIN * max(w0, h0)
    own = np.array([[-w0 / 2, -h0 / 2], [w0 / 2, h0 / 2]])

    def box(eye):
        uv, z = _proj(rot, eye, key, f)
        if not (z > MIN_DEPTH_FT).all():
            return None
        return np.array([np.minimum(uv.min(0) - pad, own[0]), np.maximum(uv.max(0) + pad, own[1])])

    back, found = 0.0, None
    while back <= (BACK_MAX_FT if wall else 0.0):
        b = box(eye0 - level * back)
        if b is not None and ((b[1] - b[0]) / [w0, h0]).max() <= MAX_GROW:
            found = b
            break
        back += BACK_STEP_FT
    if found is None:
        if wall:
            raise ValueError("no camera behind the photo's shows the whole deck")
        found = box(eye0)  # open ground: as much of it as the photo's own camera can see
        if found is None:
            return None
        lim = np.array([w0, h0]) * MAX_GROW / 2
        found = np.array([np.maximum(found[0], -lim), np.minimum(found[1], lim)])
    w, h = found[1] - found[0]
    if back == 0 and w <= w0 * (1 + SAME_FRAME) and h <= h0 * (1 + SAME_FRAME):
        return None
    ratio = min(RATIOS, key=lambda r: abs(r[0] / r[1] - w / h))
    ar = ratio[0] / ratio[1]
    w, h = max(w, h * ar), max(h, w / ar)
    k = min(1.0, LONG_EDGE / max(w, h))
    size = [int(round(w * k / 2)) * 2, int(round(h * k / 2)) * 2]
    mid = found.mean(0)
    centre = [float((w / 2 - mid[0]) * k), float((h / 2 - mid[1]) * k)]
    f1 = f * k
    eye = eye0 - level * back
    new = {**cam, "size": size, "focal_px": f1, "eye": eye.tolist(), "centre": centre,
           "hfov_deg": math.degrees(2 * math.atan(size[0] / 2 / f1)),
           "vfov_deg": math.degrees(2 * math.atan(size[1] / 2 / f1)), "camera_height_ft": float(eye[1])}
    # the 3D view draws about the camera's axis: a frame centred on it that holds the new one
    ws = int(math.ceil(max(centre[0], size[0] - centre[0]))) * 2
    hs = int(math.ceil(max(centre[1], size[1] - centre[1]))) * 2
    d = min(1.0, LONG_EDGE / max(ws, hs))
    draw = [max(2, int(round(ws * d))), max(2, int(round(hs * d)))]
    crop = [int(round(ws / 2 - centre[0])), int(round(hs / 2 - centre[1])), size[0], size[1]]
    axis = {k_: v for k_, v in new.items() if k_ != "centre"}
    axis.update(size=[ws, hs], hfov_deg=math.degrees(2 * math.atan(ws / 2 / f1)),
                vfov_deg=math.degrees(2 * math.atan(hs / 2 / f1)))
    return {"cam": new, "axis_cam": axis, "back_ft": float(back), "size": size, "centre": centre, "scale": float(k),
            "full_size": [ws, hs], "draw_size": draw, "crop": crop}


MAX_DEPTH_RATIO = 1.8  # the farthest point of the decks over the nearest, from the camera the orientation picture is
#                        drawn from: one 12 ft deck seen from 30 ft is about 1.4


def gentler(deck: dict, cam: dict, placement: dict, max_ratio: float = MAX_DEPTH_RATIO) -> dict | None:
    """For decks that reach close to the photo's camera: a camera on the same line of sight to their middle, farther
    back and with a longer lens by the same factor, turned so that the middle stays where it is in the picture (and
    as large), and the near parts are no longer many times the size of the far ones. None when cam is gentle enough already.
    The 3D view draws the orientation picture from it. Drawn from the solved camera itself, two 16 x 12 ft decks one
    behind the other, the camera 22 ft from the wall, had the near deck several times the far one's size, and the
    image model, which sets the size of the whole itself, kept that between the two whatever it was told (12-30:
    4 of 5 pictures). The solved camera's distance is often short."""
    rot, eye = np.array(cam["rotation"], float), np.array(cam["eye"], float)
    key = _key_points(deck, placement)
    depth = np.maximum((rot @ (key - eye).T).T[:, 2], MIN_DEPTH_FT)
    near, far = float(depth.min()), float(depth.max())
    if far <= near * max_ratio:
        return None
    mid = (key.min(0) + key.max(0)) / 2
    mid_depth = max(float((rot @ (mid - eye))[2]), MIN_DEPTH_FT)
    k = 1.0 + (far - max_ratio * near) / (max_ratio - 1.0) / mid_depth
    f = float(cam["focal_px"]) * k
    w, h = cam["size"]
    new_eye = mid + (eye - mid) * k
    q = rot @ (mid - eye)  # the middle in the camera's frame: with the longer lens it would stand k times off the axis
    a, b = q / np.linalg.norm(q), np.array([q[0] / k, q[1] / k, q[2]])
    b /= np.linalg.norm(b)
    v, c = np.cross(a, b), float(a @ b)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    rot = (np.eye(3) + vx + vx @ vx / (1 + c)) @ rot  # the turn that carries a onto b
    return {**cam, "rotation": rot.tolist(), "eye": new_eye.tolist(), "focal_px": f, "hfov_deg": math.degrees(2 * math.atan(w / 2 / f)),
            "vfov_deg": math.degrees(2 * math.atan(h / 2 / f)), "camera_height_ft": float(new_eye[1]),
            "gentler": {"factor": round(k, 3), "depth_ratio": [round(far / near, 2), max_ratio]}}


def project(cam: dict, pts) -> np.ndarray:
    """camera.project for a camera whose axis is not the picture's centre (cam["centre"])."""
    w, h = cam["size"]
    cx, cy = cam.get("centre") or (w / 2, h / 2)
    uv, z = _proj(np.array(cam["rotation"], float), np.array(cam["eye"], float), np.array(pts, float), cam["focal_px"])
    uv = uv + [cx, cy]
    uv[z <= 1e-6] = np.nan
    return uv


def in_frame(deck: dict, cam: dict, placement: dict) -> float:
    """The share of the deck's key points that fall inside cam's picture."""
    uv = project(cam, _key_points(deck, placement))
    w, h = cam["size"]
    ok = ~np.isnan(uv).any(1) & (uv[:, 0] >= 0) & (uv[:, 0] <= w) & (uv[:, 1] >= 0) & (uv[:, 1] <= h)
    return float(ok.mean())


def canvas(photo: bytes, cam: dict, new: dict) -> tuple[bytes, Image.Image]:
    """The photo as the new camera sees it, on the new frame: (JPEG, grey where the photo shows nothing; "L" mask,
    255 where the photo is). Not stepped back, the photo is only set in its place; stepped back, each pixel's ray is
    followed to the ground or the wall's plane (carried on without end: cut at the wall's corners, the picture tore
    there, 12-09) and from there into the photo."""
    import cv2

    src = cv2.cvtColor(np.array(Image.open(io.BytesIO(photo)).convert("RGB")), cv2.COLOR_RGB2BGR)
    h0, w0 = src.shape[:2]
    w1, h1 = new["size"]
    cx, cy = new["centre"]
    f0, f1 = float(cam["focal_px"]), float(new["focal_px"])
    rot = np.array(cam["rotation"], float)
    e0, e1 = np.array(cam["eye"], float), np.array(new["eye"], float)
    uu, vv = np.meshgrid(np.arange(w1) - cx + 0.5, np.arange(h1) - cy + 0.5)
    uv = np.c_[uu.ravel(), vv.ravel()]
    d = (rot.T @ np.c_[uv / f1, np.ones(len(uv))].T).T
    if np.allclose(e0, e1):
        q = np.c_[uv / f1, np.ones(len(uv))]  # the same eye: the same rays
    else:
        best = np.full(len(uv), np.inf)
        pts = np.zeros((len(uv), 3))
        with np.errstate(divide="ignore", invalid="ignore"):
            for t, ok in ((-e1[1] / d[:, 1], d[:, 1] < 0),                      # the ground
                          (-e1[2] / d[:, 2], d[:, 2] < 0)):                     # the wall's plane, above the ground
                p = e1 + d * t[:, None]
                ok = ok & (t > 1e-6) & (t < best) & (p[:, 1] >= -1e-6)
                best[ok] = t[ok]
                pts[ok] = p[ok]
        hit = np.isfinite(best)
        q = np.where(hit[:, None], (rot @ (pts - e0).T).T, (rot @ d.T).T)  # no plane met: as if infinitely far
    with np.errstate(divide="ignore", invalid="ignore"):
        mx = (w0 / 2 + f0 * q[:, 0] / q[:, 2] - 0.5).astype(np.float32)
        my = (h0 / 2 + f0 * q[:, 1] / q[:, 2] - 0.5).astype(np.float32)
    ok = (q[:, 2] > 1e-3) & (mx >= 0) & (mx <= w0 - 1) & (my >= 0) & (my <= h0 - 1)
    mx[~ok] = -10
    my[~ok] = -10
    out = cv2.remap(src, mx.reshape(h1, w1), my.reshape(h1, w1), cv2.INTER_AREA if f1 < f0 * 0.9 else cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_CONSTANT, borderValue=GREY[::-1])
    mask = ok.reshape(h1, w1)
    out[~mask] = GREY[::-1]
    buf = io.BytesIO()
    Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB)).save(buf, "JPEG", quality=93)
    return buf.getvalue(), Image.fromarray((mask * 255).astype(np.uint8), "L")


def fill(canvas_jpeg: bytes, size: tuple[int, int], model: str = MODEL) -> bytes:
    """The model's picture of the whole frame, at the frame's size (one image call). providers.ProviderError."""
    image, _ = providers.gemini(model, [("canvas", canvas_jpeg), PROMPT], size, IMAGE_SIZE)
    image = providers.fit_aspect(image, size)
    im = Image.open(io.BytesIO(image)).convert("RGB").resize(tuple(size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=93)
    return buf.getvalue()


def fit(answer: bytes, canvas_jpeg: bytes, known: Image.Image) -> dict:
    """Where the canvas's photo is in the answer: {scale, turn_deg, shift_px, inliers, aligned}."""
    import cv2

    g = cv2.cvtColor(np.array(Image.open(io.BytesIO(canvas_jpeg)).convert("RGB")), cv2.COLOR_RGB2GRAY)
    a = cv2.cvtColor(np.array(Image.open(io.BytesIO(answer)).convert("RGB")), cv2.COLOR_RGB2GRAY)
    k = np.array(known)
    sift = cv2.SIFT_create(6000)
    k1, d1 = sift.detectAndCompute(g, cv2.erode(k, np.ones((15, 15), np.uint8)))
    k2, d2 = sift.detectAndCompute(a, None)
    none = {"scale": None, "turn_deg": None, "shift_px": None, "inliers": 0, "aligned": False}
    if d1 is None or d2 is None or len(k1) < 8 or len(k2) < 8:
        return none
    m = [x for x, y in (p for p in cv2.BFMatcher().knnMatch(d1, d2, k=2) if len(p) == 2) if x.distance < 0.75 * y.distance]
    if len(m) < 8:
        return none
    p1 = np.float32([k1[x.queryIdx].pt for x in m])
    p2 = np.float32([k2[x.trainIdx].pt for x in m])
    mat, inl = cv2.estimateAffinePartial2D(p1, p2, method=cv2.RANSAC, ransacReprojThreshold=4.0)
    if mat is None:
        return none
    inl = inl.ravel() > 0
    scale = math.hypot(mat[0, 0], mat[1, 0])
    turn = math.degrees(math.atan2(mat[1, 0], mat[0, 0]))
    dx, dy = np.median(p2[inl] - p1[inl], axis=0)
    ok = (abs(scale - 1) < ALIGNED["scale"] and abs(turn) < ALIGNED["turn_deg"]
          and max(abs(dx), abs(dy)) < ALIGNED["shift"] * g.shape[1] and int(inl.sum()) >= ALIGNED["inliers"])
    return {"scale": round(scale, 4), "turn_deg": round(turn, 2), "shift_px": [round(float(dx), 1), round(float(dy), 1)],
            "inliers": int(inl.sum()), "aligned": bool(ok)}


def restore(answer: bytes, canvas_jpeg: bytes, known: Image.Image) -> bytes:
    """The answer with the photo itself put back where the canvas has it, soft at its edge, the answer first graded
    to the photo's tones where both show the scene."""
    import cv2

    a = np.array(Image.open(io.BytesIO(answer)).convert("RGB")).astype(np.float32)
    g = np.array(Image.open(io.BytesIO(canvas_jpeg)).convert("RGB")).astype(np.float32)
    k = np.array(known)
    sel = cv2.erode(k, np.ones((25, 25), np.uint8)) > 0
    if sel.sum() > 100:
        for ch in range(3):
            x, y = a[..., ch][sel], g[..., ch][sel]
            a[..., ch] = (a[..., ch] - x.mean()) * min(1.5, max(0.67, y.std() / max(x.std(), 1e-3))) + y.mean()
    r = max(5, int(0.01 * a.shape[1]) | 1)
    soft = cv2.GaussianBlur(cv2.erode(k, np.ones((2 * r + 1, 2 * r + 1), np.uint8)), (2 * r + 1, 2 * r + 1), 0)
    soft = soft.astype(np.float32)[..., None] / 255
    buf = io.BytesIO()
    Image.fromarray(np.clip(g * soft + a * (1 - soft), 0, 255).astype(np.uint8)).save(buf, "JPEG", quality=93)
    return buf.getvalue()


def widen(photo: bytes, deck: dict, cam: dict, placement: dict, wall: bool = True, tries: int = 2,
          model: str = MODEL) -> dict | None:
    """All of it: None when the photo holds the deck; else {photo, canvas, known, fit, tries, **frame(...)}, photo
    being the wider picture with the photo itself in it. NotAligned when no answer kept the photo in its place."""
    fr = frame(deck, cam, placement, wall)
    if fr is None:
        return None
    cv, known = canvas(photo, cam, fr["cam"])
    last = None
    for n in range(tries):
        answer = fill(cv, tuple(fr["size"]), model)
        last = fit(answer, cv, known)
        if last["aligned"]:
            return {**fr, "photo": restore(answer, cv, known), "canvas": cv, "known": known, "fit": last,
                    "tries": n + 1, "model": model, "prompt_version": PROMPT_NAME}
    raise NotAligned(f"the wider picture moved the photo: {last}")
