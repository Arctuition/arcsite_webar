"""Deck photo rendering for the canvas, while the prompt is being tuned (see tuning/README.md).

The engine draws the deck from the photo's own camera, in two calls:
  POST /api/deck/analyze  the photo and the deck: the wall marked by Gemini, the camera solved, the deck placed along
                          the wall; answers with a job and the camera for AR_Web_RenderDeckPhotoDiagram. A photo with
                          a deck already on it starts being cleaned (that deck removed) in the background.
  POST /api/deck/render   the job and the engine's two transparent renders (the deck alone, and with the ground): the
                          deck pasted on the clean photo and made real by Gemini, retried while tuning.check says the
                          photo or the deck was redrawn.

The p2 flow (DECK_FLOW, default; tuning/pipeline2.py), on the same two routes and the same canvas renders:
  /analyze  one image-model call says whether the photo has a deck and removes it, while the wall is marked on the
            photo; with a deck, the wall is marked on the cleaned photo too, and the camera that fits best (lowest
            line cost) and can hold the deck (camera.fit_problems) is kept.
  /render   the deck render pasted on the clean photo with its shadow and the photo's colour; the model polishes only the
            deck (p2l2), its answer is moved back onto the composite's pixels and pasted on the clean photo around the
            deck and its shadow, the rest of the photo kept as it was.

A deck drawn with no edge on a house wall (no ledger and no house edge), in the p2 flow (_free_p2; the rules are in
tuning/freestanding.py):
  /analyze  the photo is read first for what it is of (the scene prompt, SCENE_READINGS readings at once). A house wall
            a deck can be built against: the deck's back edge (opposite its stairs) is taken as its house edge and the
            wall flow above runs as for a deck drawn on a wall; a wall that cannot take it is refused with
            CANNOT_ATTACH. No such wall: the deck stands on the open ground, square to the camera, the camera from the
            readings' fence, else a level one 5 ft up; no wall is read and the image model is not asked.
  /render   as above, with GROUND_PROMPT (p2e2 with no house named) for a deck standing on open ground.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures as cf
import datetime as dt
import io
import json
import logging
import math
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from PIL import Image
from pydantic import BaseModel, Field

from app import gemini
from tuning import camera, check, freestanding, inputs, pipeline2, providers
from tuning.describe import _edge_no, describe
from tuning.run import FLOOR_SEEN_FT, HERE as TUNING_DIR, build_parts, prompt_text

log = logging.getLogger(__name__)

router = APIRouter()


def _decode(name: str, value: str) -> bytes:
    try:
        return base64.b64decode(value.split(",", 1)[-1], validate=False)
    except Exception as err:
        raise HTTPException(400, f"{name} is not base64") from err


CLEAN_MODEL = "gemini-3.1-flash-image"
COMPOSE_MODEL = "gemini-3.1-flash-image"
WALL_TRIES = 2
DETECT_TRIES = 2  # the model says DECK but sends no image about one call in seven; asked once more
MARK_READINGS = 3  # wall readings per picture, made at once: one reading of the garage photo in four was 2-3x off in
#                    scale or took the other wall (11-30); of three, the one most agree with was off in 1.3% of draws
RESTORE_MAX_SHARE = 0.4  # of the photo the deck-free picture may replace: real old decks took 5-27%; a doorstep or a
#                          porch taken for one, 51-74% (the model's redrawn house), and then the photo is kept
FLOW = os.environ.get("DECK_FLOW", "p2")  # "p2", or "two-step": the flow before 11-25 (v10j/v10k on the composite)
LAWN_IN_FRONT = True  # the photo's lawn stands in front of the gap under a low deck's edge (tuning/lawn.py)
P2_PROMPT = "p2e2"  # the deck kept as the engine drew it, the photo graded and the deck lit as the answer retouched
#                    them (beautify_back), the deck close up beside it when sent; p2e1: light and shadows only
#                    (blend_back); p2l2: the model restyles the deck and that part is pasted back (paste_back)
GROUND_PROMPT = "p2e2g"  # p2e2 for a deck standing on open ground: the same retouch, with no house named
SCENE_READINGS = 3  # readings of what the photo is of, made at once, for a deck sent with no edge on a house wall
SCENE_TRIES = 2  # all asked once more when no reading says
ATTACH_WHEN = ("main",)  # the readings' "house" answers with which such a deck is put against the photo's house wall;
#                          with the others ("edge", "other", "none") it stands on the open ground
CANNOT_ATTACH = ("We couldn\u2019t fit this deck against the house in this photo. Try a photo that shows the whole "
                 "wall, or draw the house wall in your design.")  # shown to the user as it is
NO_OPEN_GROUND = ("We couldn\u2019t find enough open ground for this deck in this photo. Try a photo taken from "
                  "farther back.")  # shown to the user as it is
JOB_TTL_S = 30 * 60
PROMPT_NAME = re.compile(r"[\w-]+")

_jobs: dict[str, "Job"] = {}
_jobs_lock = threading.Lock()
_cleaner = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="deck-clean")
_marker = cf.ThreadPoolExecutor(max_workers=8, thread_name_prefix="deck-marks")  # the readings of both pictures at once


@dataclass
class Job:
    created: float
    photo: bytes
    size: tuple[int, int]
    deck: dict
    marks: dict
    cam: dict
    placement: dict
    engine: dict
    clean: cf.Future | None  # None: the photo had no deck to remove
    out: Path
    composes: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)
    flow: str = "two-step"
    ground: bool = False  # the deck stands on open ground: no wall was read (GROUND_PROMPT)


def _sweep() -> None:
    now = time.time()
    with _jobs_lock:
        for key in [k for k, j in _jobs.items() if now - j.created > JOB_TTL_S]:
            del _jobs[key]  # a clean still running finishes and is dropped; a compose holding the job still gets it


def _as_jpeg_photo(data: bytes) -> tuple[bytes, tuple[int, int]]:
    """The photo as sent (a JPEG, as the canvas prepares it); anything else is re-encoded as JPEG 92."""
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as err:
        raise HTTPException(400, "photo is not an image") from err
    if im.format == "JPEG":
        return data, im.size
    out = io.BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=92)
    return out.getvalue(), im.size


def _house_wall(deck: dict) -> dict | None:
    """The exported wall run on the deck's main house edge -- the one describe.Frame measures along (the longest of
    the ledger and house edges) -- else the first one, else none (old engines). Not simply the first: for a deck
    wrapping a corner the first can be the side wall, which runs across the frame's x, so both its ends seemed past
    the deck's (webar's L deck, 11-29: put past the photo's left corner instead of its right one)."""
    walls = [w for w in deck.get("walls") or [] if isinstance(w, dict) and "a" in w and "b" in w]
    if not walls:
        return None
    try:
        pts = deck["outline"]
        house = [_edge_no(e) for e in (deck.get("ledger") or []) + (deck.get("house") or [])]
        main = max(house, key=lambda i: math.dist(pts[i], pts[(i + 1) % len(pts)]))
    except (KeyError, TypeError, ValueError, IndexError):
        return walls[0]
    return next((w for w in walls if w.get("edge") == main), walls[0])


def _with_main_edge(deck: dict, placement: dict) -> dict:
    """The deck as placed: with the house edge chosen as the photo's wall (camera.choose_wall), so describe, the stairs
    note and the camera all measure along the same wall."""
    return {**deck, "main_edge": placement["main_edge"]} if placement.get("main_edge") is not None else deck


def _finite(values) -> bool:
    return all(isinstance(v, (int, float)) and math.isfinite(v) for v in values)


def _solve(marks: dict, jpeg: bytes, size: tuple[int, int], deck: dict) -> tuple[dict, dict, dict]:
    """camera.solve + place + engine_camera; raises ValueError with a reason when no usable camera comes out."""
    w, h = size
    try:
        if not marks.get("base_line") and not (marks.get("existing_deck") or {}).get("surface_line"):
            raise ValueError("the analysis found no wall ground line (nor an existing deck's floor line) in the photo")
        cam = camera.solve(marks, w, h, camera.detect_lines(jpeg))
        if not _finite([cam["wall_length_ft"], cam["camera_height_ft"], cam["hfov_deg"]]) or cam["wall_length_ft"] <= 0:
            raise ValueError("the solved camera is degenerate (wall length or camera height is not usable)")
        walls = [w for w in deck.get("walls") or [] if isinstance(w, dict) and "a" in w and "b" in w]
        deck, placement, tried = camera.choose_wall(deck, cam, walls, _house_wall(deck),
                                                    marks.get("side_wall"))
        if tried:  # the deck is drawn along the wall chosen as the photo's: the job's deck carries it (main_edge)
            placement = {**placement, "main_edge": deck["main_edge"], "walls_tried": tried}
        eng = camera.engine_camera(deck, cam, placement)
    except ValueError:
        raise
    except Exception as err:  # marks of the wrong shape (AttributeError, TypeError, ...), cv2.error from the lines
        log.warning("deck wall: the marks could not be solved", exc_info=True)
        raise ValueError(f"the wall marks could not be solved: {err!r}") from err
    engine = {"projection": "perspective", "eye": [float(v) for v in eng["eye"]],
              "target": [float(v) for v in eng["target"]], "up": [float(v) for v in eng["up"]],
              "fovDeg": float(eng["fovDeg"])}
    if not _finite(engine["eye"] + engine["target"] + engine["up"] + [engine["fovDeg"]]):
        raise ValueError("the solved camera is degenerate (not finite)")
    placement = {k: (float(v) if isinstance(v, (int, float)) and k != "main_edge" else v) for k, v in placement.items()}
    problems = camera.fit_problems(deck, cam, placement)
    if problems:  # a deck mostly out of the picture, or shrunk to a dot by a broken camera, looks wrong however drawn
        raise PhotoDoesNotFit("this photo cannot show this deck: " + "; ".join(problems))
    return cam, placement, engine


class PhotoDoesNotFit(ValueError):
    """The camera is fine but the deck cannot stand where this photo puts it: ask for another photo."""


def _write(out: Path, files: dict[str, bytes | str | dict]) -> None:
    """Keep what went in and came out under tuning/out/live/ (not committed); never fails the request."""
    try:
        out.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            if isinstance(data, dict):
                data = json.dumps(data, indent=2, default=str)
            (out / name).write_bytes(data if isinstance(data, bytes) else data.encode())
    except OSError as err:
        log.warning("could not keep %s: %s", out, err)


class WallRequest(BaseModel):
    photo: str = Field(description="the house photo, base64 JPEG (long side 2048, quality 92)")
    deck: dict = Field(description="the deck as the engine exports it (DeckPhotoDeck.json)")


@router.post("/api/deck/analyze")
async def analyze(req: WallRequest) -> dict:
    _sweep()
    t0 = time.time()
    photo, size = await run_in_threadpool(_as_jpeg_photo, _decode("photo", req.photo))
    free = FLOW == "p2" and _no_house_edge(req.deck)
    if free:  # drawn with no edge on a house wall: one edge is taken as its back, and from here on as its house edge
        try:
            edge = freestanding.back_edge(req.deck)
        except (KeyError, ValueError, TypeError, IndexError) as err:
            raise HTTPException(400, f"deck: {err}") from err
        req.deck = {**req.deck, "house": [edge], "back_edge": edge}
    try:
        describe(req.deck)
        float(req.deck["height_in"])
    except (KeyError, ValueError, TypeError, IndexError) as err:
        raise HTTPException(400, f"deck: {err}") from err

    if FLOW == "p2":
        return await (_free_p2 if free else _wall_p2)(req, photo, size, t0)

    # The model's marks differ from call to call, and now and then give no camera (one in two angled tries, 11-24):
    # asked once more before the photo is given up on.
    for attempt in range(WALL_TRIES):
        try:
            marks = await run_in_threadpool(camera.mark_wall, photo)
        except gemini.GeminiError as err:
            raise HTTPException(502, f"wall analysis: {err}") from err
        if not isinstance(marks, dict):
            raise HTTPException(502, "wall analysis: the answer is not a JSON object")
        try:
            cam, placement, engine = await run_in_threadpool(_solve, marks, photo, size, req.deck)
            break
        except ValueError as err:  # PhotoDoesNotFit too: another answer may mark a longer wall
            log.warning("deck wall: try %d of %d gave no camera: %s", attempt + 1, WALL_TRIES, err)
            if attempt + 1 == WALL_TRIES:
                raise HTTPException(422, str(err)) from err
    existing = bool(marks.get("existing_deck"))  # the paid clean starts only once the camera is usable
    clean = _cleaner.submit(inputs.clean_photo, photo, CLEAN_MODEL) if existing else None

    key = secrets.token_urlsafe(12)
    out = TUNING_DIR / "out" / "live" / f"{dt.datetime.now():%m%d-%H%M%S}-two-step"
    wall = {"label": marks.get("label"), "hfov_deg": float(cam["hfov_deg"]),
            "camera_height_ft": float(cam["camera_height_ft"]), "wall_length_ft": float(cam["wall_length_ft"]),
            "placement": placement, "existing_deck": existing}
    with _jobs_lock:
        _jobs[key] = Job(time.time(), photo, size, _with_main_edge(req.deck, placement), marks, cam, placement, engine,
                         clean, out)
    seconds = round(time.time() - t0, 1)
    solved = {k: v for k, v in cam.items() if k not in ("snapped_lines",)}
    await run_in_threadpool(_write, out, {"photo.jpg": photo, "deck.json": req.deck, "wall.json": {
        "job": key, "size": size, "marks": marks, "solved": solved, "wall": wall, "camera": engine,
        "seconds": seconds}})
    log.info("deck wall %s: %s, %.1f s", key, wall["label"], seconds)
    return {"job": key, "width": size[0], "height": size[1], "camera": engine, "wall": wall, "seconds": seconds}


def _detect(photo: bytes) -> dict:
    """pipeline2.detect_clean, asked again while it says DECK with no image. {verdict: DECK|NONE|None, text, image,
    tries}; verdict DECK with image None when every try said DECK and sent no image, None when detection failed."""
    said_deck, last = False, None
    for k in range(DETECT_TRIES):
        try:
            return {**pipeline2.detect_clean(photo), "tries": k + 1}
        except pipeline2.NoCleanImage as err:
            said_deck, last = True, err
        except Exception as err:  # noqa: BLE001 -- the wall marks then say whether there is a deck
            last = err
        log.warning("deck wall p2: deck detection, try %d of %d: %s", k + 1, DETECT_TRIES, last)
    return {"verdict": "DECK" if said_deck else None, "text": str(last)[:200], "image": None, "tries": DETECT_TRIES}


def _p2_cameras(photo: bytes, size: tuple[int, int], deck: dict) -> dict:
    """Steps 1-3 of the p2 flow: {verdict, clean (None without a deck), src, marks, cam, placement, engine}, raising
    HTTPException when no source gives a camera that can hold the deck (422), or when the model answered none of the
    readings (502). Each source (the photo, and the photo without its old deck) is marked MARK_READINGS times at once,
    and the camera the readings agree on most is taken."""
    def solve(jpeg: bytes):
        marks = camera.mark_wall(jpeg)
        if not isinstance(marks, dict):  # no answer to read, like a call that failed
            raise gemini.GeminiError("the wall analysis answer is not a JSON object")
        return (marks, *_solve(marks, jpeg, size, deck))

    def read(jpeg: bytes) -> list:
        return [_marker.submit(solve, jpeg) for _ in range(MARK_READINGS)]

    def outcomes(futs: list) -> list:  # (reading or None, error or None) per future, in order
        out = []
        for fut in futs:
            try:
                out.append((fut.result(), None))
            except (ValueError, gemini.GeminiError) as err:  # PhotoDoesNotFit too
                out.append((None, err))
        return out

    detect = _cleaner.submit(_detect, photo)
    sources = {"original": photo}
    futures = {"original": read(photo)}
    det = detect.result()
    clean = det["image"] if det["verdict"] == "DECK" else None
    original = None if clean is not None else outcomes(futures["original"])  # waited for only when they decide
    if clean is None:
        seen = [r[0].get("existing_deck") for r, _ in original if r is not None]
        # The detection said DECK and sent no picture, failed outright, or said NONE: the wall readings, made at the
        # same time, say whether the photo has a deck too (a 0.6 ft platform deck the detection called NONE, 11-29),
        # when most of them see one: a single reading has called a doorstep a deck (the garage photo, 11-30). Going on
        # with a deck still in the photo puts the new deck on top of it.
        has_deck = det["verdict"] == "DECK" or (bool(seen) and sum(bool(s) for s in seen) * 2 > len(seen))
        if has_deck:
            try:
                clean = inputs.clean_photo(photo, CLEAN_MODEL)
                det["cleaned_by"] = "inputs.clean_photo"
            except Exception as err:  # noqa: BLE001
                log.warning("deck wall p2: the photo's deck could not be removed: %s", err)
                raise HTTPException(502, "the photo has a deck that could not be removed; try again") from err
    if clean is not None:
        # The image model shifts and zooms the picture a little when it removes a deck (up to 56 px and 2.5%, 11-30):
        # marked as it came, the camera is found for that picture, and the deck lands off its place in the photo.
        clean, det["clean_moved"] = pipeline2.register(clean, photo, Image.new("L", size, 0))
        sources["cleaned"] = clean
        futures["cleaned"] = read(clean)

    if original is None:
        original = outcomes(futures["original"])
    seen = [r[0].get("existing_deck") for r, _ in original if r is not None]
    readings, errors, unfit, unanswered = [], [], [], []
    done = {"original": original}
    for attempt in range(WALL_TRIES):  # the marks differ from call to call; with none usable, all are asked again
        for src, futs in futures.items():
            for reading, err in done.get(src) or outcomes(futs):
                if reading is not None:
                    readings.append((src, reading))
                elif isinstance(err, PhotoDoesNotFit):
                    unfit.append(str(err))
                elif isinstance(err, gemini.GeminiError):  # the model gave no answer: nothing is known of the photo
                    unanswered.append(f"{src}: {err}")
                else:
                    errors.append(f"{src}: {err}")
        if readings or attempt + 1 == WALL_TRIES:
            break
        log.warning("deck wall p2: try %d of %d gave no camera: %s", attempt + 1, WALL_TRIES,
                    errors + unfit + unanswered)
        futures, done = {src: read(jpeg) for src, jpeg in sources.items()}, {}
    if not readings:
        if not (errors or unfit):
            # Not one reading was answered (the model out of reach, timed out, rate limited): the model's failure,
            # worth another try, and no word on the photo or the deck. Answered 422 like a deck that does not fit,
            # it told the user of a deck with no edge on a house wall to change the photo or draw the wall (12-07).
            raise HTTPException(502, "wall analysis: " + ("; ".join(unanswered[-2:]) or "no answer"))
        raise HTTPException(422, unfit[-1] if unfit else "; ".join(errors[-2:]))
    centre = [sum(p[i] for p in deck["outline"]) / len(deck["outline"]) for i in range(2)]
    best = camera.agreed_reading([{"cam": r[1], "engine": r[3]} for _, r in readings], centre)
    src, (marks, cam, placement, engine) = readings[best]
    # where the photo's old deck is, by a reading of the original photo that sees it (the cleaned one has none)
    old_box = next((r[0]["existing_deck"].get("box") for s, r in readings
                    if s == "original" and isinstance(r[0].get("existing_deck"), dict)
                    and r[0]["existing_deck"].get("box")), None)
    return {"verdict": det["verdict"], "detect_text": det.get("text"), "detect_tries": det.get("tries"), "old_box": old_box,
            "cleaned_by": det.get("cleaned_by", "detect_clean" if clean is not None else None),
            "clean_moved": det.get("clean_moved"), "old_deck_seen": [bool(s) for s in seen],
            "clean": clean, "src": src, "marks": marks,
            "cam": cam, "placement": placement, "engine": engine,
            "readings": [{"source": s, "scale_from": r[1]["scale_from"], "wall_length_ft": round(float(r[1]["wall_length_ft"]), 1),
                          "camera_height_ft": round(float(r[1]["camera_height_ft"]), 1),
                          "main_edge": r[2].get("main_edge"), "how": r[2].get("how"),
                          "fit_cost": round(float(r[1]["fit_cost"]), 5), "chosen": i == best}
                         for i, (s, r) in enumerate(readings)],
            "failed_readings": errors + unfit + unanswered,
            "lights": [r[0].get("light") for _, r in readings if isinstance(r[0].get("light"), dict)]}


def _no_house_edge(deck: dict) -> bool:
    """A deck drawn with no edge on a house wall: it has an outline and neither a ledger nor a house edge."""
    return isinstance(deck.get("outline"), list) and not ((deck.get("ledger") or []) + (deck.get("house") or []))


def _read_scene(photo: bytes) -> dict:
    """What the photo is of, for a deck sent with no edge on a house wall: SCENE_READINGS answers to the scene prompt
    (tuning/prompts/scene.txt), made at once; all asked once more when none says. {answers, errors, seconds}."""
    prompt = (TUNING_DIR / "prompts" / "scene.txt").read_text().strip()

    def ask() -> dict:
        answer = gemini.analyze([prompt, (photo, "image/jpeg")], timeout=120)
        if not isinstance(answer, dict):
            raise ValueError("the scene analysis answer is not a JSON object")
        return answer

    t0 = time.time()
    answers, errors = [], []
    for attempt in range(SCENE_TRIES):
        for fut in [_marker.submit(ask) for _ in range(SCENE_READINGS)]:
            try:
                answers.append(fut.result())
            except (ValueError, gemini.GeminiError) as err:
                errors.append(str(err)[:200])
        if freestanding.house_vote(answers) is not None:
            break
        log.warning("deck scene: try %d of %d, no reading says what the photo is of: %s", attempt + 1, SCENE_TRIES,
                    errors)
    return {"answers": answers, "errors": errors, "seconds": round(time.time() - t0, 1)}


def _ground_cameras(size: tuple[int, int], deck: dict, answers: list) -> dict:
    """What _p2_cameras gives, for a deck standing on open ground in a photo with no house wall to put it against: the
    camera from the scene readings (freestanding.ground_spec: their fence, else a level camera 5 ft up), the deck on
    the open ground, square to the camera. No wall is read, and the image model is not asked whether the photo has a
    deck already. Raises HTTPException(422, NO_OPEN_GROUND) when the photo has no room for the deck."""
    try:
        spec = freestanding.ground_spec(deck, size, answers)
        cam = camera.ground_camera(size, spec)
        placement = camera.place(deck, cam, None)
        eng = camera.engine_camera(deck, cam, placement)
        engine = {"projection": "perspective", "eye": [float(v) for v in eng["eye"]],
                  "target": [float(v) for v in eng["target"]], "up": [float(v) for v in eng["up"]],
                  "fovDeg": float(eng["fovDeg"])}
        if not _finite(engine["eye"] + engine["target"] + engine["up"] + [engine["fovDeg"]]):
            raise ValueError("the ground camera is degenerate (not finite)")
        placement = {k: (float(v) if isinstance(v, (int, float)) else v) for k, v in placement.items()}
        problems = camera.fit_problems(deck, cam, placement)
        if problems:
            raise ValueError("this photo cannot show this deck: " + "; ".join(problems))
    except (KeyError, TypeError, ValueError, IndexError) as err:
        log.warning("deck ground: no place for the deck in this photo: %s", err)
        raise HTTPException(422, NO_OPEN_GROUND) from err
    lights = freestanding.lights(answers)
    return {"verdict": None, "detect_text": "not asked: the deck stands on open ground", "detect_tries": 0,
            "old_box": None, "cleaned_by": None, "clean_moved": None, "old_deck_seen": [], "clean": None,
            "src": "original",
            "marks": {"label": f"open ground, the camera from {'a fence' if spec['camera_from'] == 'fence' else 'the default'}",
                      "light": camera.voted_light(lights)},
            "cam": cam, "placement": placement, "engine": engine, "readings": [], "failed_readings": [],
            "lights": lights, "ground": spec}


async def _free_p2(req: "WallRequest", photo: bytes, size: tuple[int, int], t0: float) -> dict:
    """A deck drawn with no edge on a house wall (req.deck carries its back edge as its house edge): against the
    photo's house wall when the photo shows one (the wall flow, as for a deck drawn on a wall), on the open ground
    when it shows none. A deck the photo's house wall cannot take is refused with what to do about it."""
    scene = await run_in_threadpool(_read_scene, photo)
    house = freestanding.house_vote(scene["answers"])
    if house is None:
        raise HTTPException(502, "scene analysis: " + ("; ".join(scene["errors"][-2:]) or "no answer"))
    free = {"back_edge": req.deck["back_edge"], "house": house,
            "houses": [a.get("house") for a in scene["answers"]], "scene_seconds": scene["seconds"]}
    ground = None
    if house in ATTACH_WHEN:
        walls = freestanding.notch_walls(req.deck)
        if walls:  # an L: round the house's corner, its inner corner's two edges on the two walls, not its back edge
            req.deck = {**req.deck, "house": [w["edge"] for w in walls], "walls": walls}
        free["house_edges"] = list(req.deck["house"])
        # the edges put against the house, each [[x, y], [x, y]] in the outline's feet: the 3D view draws the deck
        # with no railing along them (the engine's "bareEdges"), as it draws none along a wall drawn in the design
        pts = req.deck["outline"]
        bare = [[[float(v) for v in pts[i][:2]], [float(v) for v in pts[(i + 1) % len(pts)][:2]]]
                for i in free["house_edges"]]
        try:
            answer = await _wall_p2(req, photo, size, t0)
        except HTTPException as err:
            if err.status_code != 422:
                raise
            log.warning("deck free: the photo's house wall cannot take the deck: %s", err.detail)
            raise HTTPException(422, CANNOT_ATTACH) from err
        free["mode"] = "attached"
        answer = {**answer, "bare_edges": bare}
    else:
        r = await run_in_threadpool(_ground_cameras, size, req.deck, scene["answers"])
        answer = await _wall_p2(req, photo, size, t0, r)
        ground = r["ground"]
        free.update(mode="standalone", camera_from=ground["camera_from"], placed=ground["placed"])
    with _jobs_lock:
        job = _jobs.get(answer["job"])
    if job is not None:  # beside wall.json: what the photo was read as, and where the deck was put by it
        await run_in_threadpool(_write, job.out, {"scene.json": {
            **free, "errors": scene["errors"], "ground": ground, "answers": scene["answers"]}})
    log.info("deck free %s: house %s (%s), %s", answer["job"], house, free["houses"], free["mode"])
    return {**answer, "wall": {**answer["wall"], **free}}


async def _wall_p2(req: "WallRequest", photo: bytes, size: tuple[int, int], t0: float, r: dict | None = None) -> dict:
    if r is None:  # given: the cameras of a deck standing on open ground (_ground_cameras), no wall read
        r = await run_in_threadpool(_p2_cameras, photo, size, req.deck)
    clean, base, restored = None, None, None
    if r["clean"] is not None:  # the photo itself, with the model's picture only where the old deck was
        base, restored = await run_in_threadpool(pipeline2.restore_photo, photo, r["clean"], r["old_box"])
        if restored.get("share", 0) > RESTORE_MAX_SHARE:  # not an old deck taken away but the house redrawn
            base, restored = photo, {**restored, "kept_photo": f"would replace {restored['share']:.0%} of it"}
        clean = cf.Future()
        clean.set_result(base)
    key = secrets.token_urlsafe(12)
    out = TUNING_DIR / "out" / "live" / f"{dt.datetime.now():%m%d-%H%M%S}-p2"
    cam, placement, engine = r["cam"], r["placement"], r["engine"]
    wall = {"label": r["marks"].get("label"), "hfov_deg": float(cam["hfov_deg"]),
            "camera_height_ft": float(cam["camera_height_ft"]), "wall_length_ft": float(cam["wall_length_ft"]),
            "placement": placement, "existing_deck": base is not None and base is not photo, "solved_on": r["src"],
            "readings": len(r["readings"])}
    try:  # the deck close up from the photo's eye, which the 3D view draws for the image model to see its parts by
        detail = camera.detail_camera(_with_main_edge(req.deck, placement), cam, placement)
    except Exception:  # noqa: BLE001 -- the rendering goes on without it
        log.warning("deck wall p2: no close-up camera", exc_info=True)
        detail = None
    try:  # the photo's sun, which the 3D view draws the deck in rather than its own, as most readings saw it
        light = camera.sun_light(_with_main_edge(req.deck, placement), cam, {"light": camera.voted_light(r["lights"])})
    except Exception:  # noqa: BLE001 -- drawn in the view's own sun then
        log.warning("deck wall p2: no light", exc_info=True)
        light = None
    with _jobs_lock:
        _jobs[key] = Job(time.time(), photo, size, _with_main_edge(req.deck, placement), r["marks"], cam, placement,
                         engine, clean, out, flow="p2", ground=r.get("ground") is not None)
    seconds = round(time.time() - t0, 1)
    solved = {k: v for k, v in cam.items() if k not in ("snapped_lines",)}
    files = {"photo.jpg": photo, "deck.json": req.deck, "wall.json": {
        "job": key, "flow": "p2", "size": size,
        "detect": {"verdict": r["verdict"], "text": r["detect_text"], "tries": r["detect_tries"],
                   "old_deck_seen": r["old_deck_seen"], "cleaned_by": r["cleaned_by"], "clean_moved": r["clean_moved"],
                   "old_box": r["old_box"], "restored": restored},
        "readings": r["readings"], "failed_readings": r["failed_readings"], "detail": detail, "light": light, "marks": r["marks"], "solved": solved, "wall": wall, "camera": engine,
        "seconds": seconds}}
    if r["clean"] is not None:
        files["clean.jpg"] = r["clean"]
        files["base.jpg"] = base
    await run_in_threadpool(_write, out, files)
    log.info("deck wall p2 %s: %s on the %s photo (deck: %s), %.1f s", key, wall["label"], r["src"], r["verdict"], seconds)
    return {"job": key, "width": size[0], "height": size[1], "camera": engine, "wall": wall, "seconds": seconds,
            **({"detail": detail} if detail else {}), **({"light": light} if light else {})}


class ComposeRequest(BaseModel):
    job: str
    deck_png: str = Field(description="the engine's render of the deck alone, transparent, base64 PNG")
    ground_png: str = Field(description="the same camera with the ground shown, base64 PNG")
    detail_png: str | None = Field(None, description="the deck alone from analyze's detail camera, at its size, "
                                                      "transparent, base64 PNG: the deck close up for the image model")
    style: str
    model: str | None = None
    prompt: str | None = None  # "auto" (default): v10k when the camera sees the deck floor, else v10j
    retry: int = Field(2, ge=0, le=4)


def _render_png(name: str, data: bytes, size: tuple[int, int]) -> Image.Image:
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as err:
        raise HTTPException(400, f"{name} is not an image") from err
    im = im.convert("RGBA")
    return im if im.size == size else im.resize(size, Image.LANCZOS)


def _composite(clean: bytes, deck: Image.Image) -> bytes:
    out = io.BytesIO()
    Image.alpha_composite(Image.open(io.BytesIO(clean)).convert("RGBA"), deck).convert("RGB").save(out, "JPEG", quality=92)
    return out.getvalue()


def _detail_jpeg(data: bytes) -> bytes | None:
    """The close-up of the deck as the image model sees it: cut to the deck with a margin, on light grey; None when
    it is not an image or shows no deck."""
    try:
        im = Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception:  # noqa: BLE001 -- the rendering goes on without it
        return None
    box = im.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
    if box is None:
        return None
    pad = round(0.04 * max(im.size))
    box = (max(0, box[0] - pad), max(0, box[1] - pad), min(im.width, box[2] + pad), min(im.height, box[3] + pad))
    im = im.crop(box)
    flat = Image.new("RGBA", im.size, (232, 232, 232, 255))
    flat.alpha_composite(im)
    out = io.BytesIO()
    flat.convert("RGB").save(out, "JPEG", quality=92)
    return out.getvalue()


def _png(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _attempts(model: str, parts: list, size: tuple[int, int], composite: bytes, alpha: Image.Image, retry: int,
              fix=None):
    """Up to 1 + retry edits; stop at the first that keeps the photo and the deck, else keep the best by check.rank.
    A provider failure after a scored result keeps that result; before one, it is raised."""
    scores, best = [], None
    for _ in range(retry + 1):
        try:
            image, _note = providers.edit(model, parts, size)
        except providers.ProviderError:
            if best is None:
                raise
            log.warning("deck compose: a retry failed, keeping the best so far", exc_info=True)
            break
        if fix is not None:  # p2: the answer moved back onto the composite's pixels before it is scored
            image = fix(image)
        sc = {"photo": round(check.drift(image, composite, alpha), 2), "deck": round(check.deck(image, composite, alpha), 2)}
        scores.append(sc)
        if best is None or check.rank(sc) > best[0]:
            best = (check.rank(sc), image, sc)
        if check.passes(sc):
            break
    return best[1], best[2], scores


@router.post("/api/deck/render")
async def render(req: ComposeRequest) -> dict:
    _sweep()
    t0 = time.time()
    looks = json.loads((TUNING_DIR / "styles.json").read_text())
    blending = (req.prompt or "auto") == "auto" or (req.prompt or "").startswith("p2e")
    if req.style not in looks and not blending:  # the blend prompts send no style words: any style id is a label
        raise HTTPException(400, f"unknown style {req.style}")
    with _jobs_lock:
        job = _jobs.get(req.job)
    if job is None:
        raise HTTPException(404, "unknown or expired job; send the photo to /api/deck/analyze again")
    prompt_name = req.prompt or "auto"
    if prompt_name == "auto" and job.flow == "p2":
        prompt_name = GROUND_PROMPT if job.ground else P2_PROMPT
    if prompt_name == "auto":
        seen = job.cam["camera_height_ft"] > float(job.deck["height_in"]) / 12 + FLOOR_SEEN_FT
        prompt_name = "v10k" if seen else "v10j"
    template_path = TUNING_DIR / "prompts" / f"{prompt_name}.txt"
    if not PROMPT_NAME.fullmatch(prompt_name) or not template_path.is_file():
        raise HTTPException(400, f"unknown prompt {prompt_name}")
    model = req.model or COMPOSE_MODEL
    deck_raw, ground_raw = _decode("deck_png", req.deck_png), _decode("ground_png", req.ground_png)
    detail_raw = _decode("detail_png", req.detail_png) if req.detail_png else None

    def above() -> Image.Image:
        return inputs.above_ground(_render_png("deck_png", deck_raw, job.size), _render_png("ground_png", ground_raw, job.size))

    deck_im = await run_in_threadpool(above)
    if deck_im.getchannel("A").getbbox() is None:  # nothing to polish: the model would only be asked to keep the photo
        raise HTTPException(422, "the 3D view drew no deck from this camera; send the photo to /api/deck/analyze again")
    t_clean = time.time()
    if job.clean is None:
        clean = job.photo
    else:
        try:
            clean = await asyncio.wrap_future(job.clean)
        except Exception as err:  # providers.ProviderError, or an answer that is not an image
            raise HTTPException(502, f"removing the existing deck: {err}") from err
    clean_wait = round(time.time() - t_clean, 1)
    p2 = None
    if job.flow == "p2":
        ground_im = await run_in_threadpool(_render_png, "ground_png", ground_raw, job.size)
        p2 = await run_in_threadpool(
            pipeline2.compose_images, clean, deck_im, ground_im,
            lawn={"deck": job.deck, "cam": job.cam, "placement": job.placement} if LAWN_IN_FRONT else None)
        if (p2.get("lawn") or {}).get("error"):
            log.warning("deck render %s: the lawn in front of the deck's edge was skipped: %s", req.job, p2["lawn"]["error"])
        composite = p2["rich"]
    else:
        composite = await run_in_threadpool(_composite, clean, deck_im)
    alpha = deck_im.getchannel("A")

    deck_text, furniture = describe(job.deck)
    try:  # where the stairs fall in this photo; a flight running out of the frame is named, so none is made up
        stairs = camera.stairs_note(job.deck, job.cam, job.placement)
    except Exception:  # noqa: BLE001 -- an odd stairs entry must not cost the rendering
        log.warning("deck compose: no stairs note", exc_info=True)
        stairs = camera.IN_VIEW_STAIRS
    template = template_path.read_text()
    detail = None
    if detail_raw is not None:
        detail = await run_in_threadpool(_detail_jpeg, detail_raw)
    # [[detail]] ... [[/detail]]: the close-up and what it is, only when the client drew one
    template = re.sub(r"\[\[detail\]\](.*?)\[\[/detail\]\]", (lambda m: m.group(1)) if detail else "", template,
                      flags=re.S)
    if "{furniture}" in template and not prompt_name.startswith("v10"):  # the p2 prompts list it only when seen
        seen = job.cam["camera_height_ft"] > float(job.deck["height_in"]) / 12 + FLOOR_SEEN_FT
        template = template.replace("{furniture}", pipeline2.furniture_block(furniture) if seen else "")
    try:
        parts = build_parts(template, clean, {"composite": composite, "composite-clean": composite, "clean": clean,
                                              **({"detail": detail} if detail else {})},
                            deck_text, furniture, looks.get(req.style, ""), stairs)
    except KeyError as err:
        raise HTTPException(400, f"prompt {prompt_name} needs an image this flow does not have: {err}") from err

    try:
        fix = (lambda im: pipeline2.register(im, composite, alpha)[0]) if p2 else None
        blend = p2 is not None and prompt_name.startswith("p2e")
        # blend_back takes no shape from the answer, so a redrawn deck is no reason to ask again
        retry = 0 if blend else req.retry
        image, scores, attempts = await run_in_threadpool(_attempts, model, parts, job.size, composite, alpha, retry,
                                                          fix)
    except providers.ProviderError as err:
        raise HTTPException(502, str(err)) from err
    polished, ai_deck = None, None
    if p2:  # the rest of the photo stays the photo
        polished = image
        if blend and prompt_name >= "p2e3":  # the answer's deck, part by part, where it is the engine's made real
            image, ai_deck = await run_in_threadpool(pipeline2.ai_deck_back, image, composite, clean, alpha, p2["shadow"])
        elif blend:  # the engine's deck as drawn, with the answer's light on it and its shadows around it
            back = pipeline2.beautify_back if prompt_name >= "p2e2" else pipeline2.blend_back
            image = await run_in_threadpool(back, image, composite, clean, alpha, p2["shadow"])
        else:  # only the deck and its shadow come from the answer
            image = await run_in_threadpool(pipeline2.paste_back, image, clean, alpha, p2["shadow"], 25, 8.0, True)
    jpeg = await run_in_threadpool(providers.as_jpeg, image)
    width, height = Image.open(io.BytesIO(jpeg)).size
    passed = check.passes(scores)
    seconds = round(time.time() - t0, 1)
    text = prompt_text(parts)

    with job.lock:
        job.composes += 1
        out = job.out if job.composes == 1 else job.out / f"compose-{job.composes}"
    files = {"deck.png": deck_raw, "ground.png": ground_raw, "deck-above-ground.png": await run_in_threadpool(_png, deck_im),
             "composite.jpg": composite, "result.jpg": jpeg, "meta.json": {
                 "job": req.job, "flow": job.flow, "style": req.style, "model": model, "prompt_version": prompt_name,
                 "retry": retry,
                 "camera": job.engine, "camera_height_ft": job.cam["camera_height_ft"], "placement": job.placement,
                 "attempts": attempts, "kept": scores, "passed": passed, "cleaned": job.clean is not None,
                 "ai_deck": ai_deck,
                 "lawn": p2.get("lawn") if p2 else None,
                 "seconds": seconds, "clean_wait_s": clean_wait, "prompt": text}}
    if job.clean is not None:  # p2: the photo with the old deck's place from clean.jpg, which analyze kept
        files["base.jpg" if job.flow == "p2" else "clean.jpg"] = clean
    if detail_raw is not None:
        files["detail.png"] = detail_raw
    if polished is not None:
        files["polished.jpg"] = await run_in_threadpool(providers.as_jpeg, polished)
    await run_in_threadpool(_write, out, files)
    log.info("deck compose %s: %s %s %s, %s, %.1f s", req.job, req.style, model, prompt_name, attempts, seconds)
    return {
        "image": base64.b64encode(jpeg).decode(),
        "mime": "image/jpeg",
        "width": width,
        "height": height,
        "seconds": seconds,
        "model": model,
        "prompt_version": prompt_name,
        "prompt": text,
        "attempts": attempts,
        "passed": passed,
        "cleaned": job.clean is not None,
    }
