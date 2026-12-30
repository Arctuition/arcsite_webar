"""More decks than one in a rendering (12-30): the drawing's other decks, carried with the deck the rendering is made
of (the main deck: the one the photo's camera is solved for) as deck["others"].

The 3D view's pictures hold every deck of the drawing already -- it draws its whole scene, each deck where the
drawing has it --, so nothing here places one: what the others change is what must fit the frame (tuning/widen.py),
where the high views look (tuning/oneshot.py), which edge a deck drawn on no wall has its back on
(tuning/freestanding.py), and what the plan and the prompt say (tuning/oneshot.py). Run on two decks with a plan and a
prompt of the main one alone, the model built that one and turned the other into a stair (12-30).

A request names them as "others": [{"deck": <a deck as the engine exports it, in its own frame>, "at": [x, y],
"turn_deg": t}], `at` where that deck's frame has its origin in the main deck's frame (outline feet) and turn_deg
how far its axes are turned counter-clockwise from the main deck's. normalize() brings each into the main deck's
frame once; from there on an other deck is {"outline", "height_in", "railing", "stairs", "furniture"} in that frame,
its edges numbered as in its own outline.
"""
from __future__ import annotations

import math

MAX_OTHERS = 5
NEAR_FT = 0.5  # a deck this close outside an edge stands against it
RISER_RUN_FT = 0.83  # camera.deck_points


def normalize(others) -> list[dict]:
    """A request's "others" as decks in the main deck's frame. Raises ValueError for one that is no deck."""
    if others is None:
        return []
    if not isinstance(others, list):
        raise ValueError("others must be a list")
    if len(others) > MAX_OTHERS:
        raise ValueError(f"others holds {len(others)} decks: at most {MAX_OTHERS} besides the deck itself")
    out = []
    for i, each in enumerate(others):
        try:
            deck = each["deck"]
            at = each.get("at") or [0.0, 0.0]
            ax, ay, t = float(at[0]), float(at[1]), math.radians(float(each.get("turn_deg") or 0.0))
            pts = [(float(p[0]), float(p[1])) for p in deck["outline"]]
            height = float(deck["height_in"])
        except (KeyError, TypeError, ValueError, IndexError) as err:
            raise ValueError(f"others[{i}]: {err!r}") from err
        if len(pts) < 3 or not all(math.isfinite(v) for v in (ax, ay, t, height, *(c for p in pts for c in p))):
            raise ValueError(f"others[{i}]: an outline of three points or more and finite numbers")
        c, s = math.cos(t), math.sin(t)

        def put(p, c=c, s=s, ax=ax, ay=ay):
            return [round(ax + p[0] * c - p[1] * s, 4), round(ay + p[0] * s + p[1] * c, 4)]

        furniture = []
        for f in deck.get("furniture") or []:
            try:
                furniture.append({**f, "center": put(f["center"]),
                                  "angle": float(f.get("angle", 0)) + math.degrees(t)})
            except (KeyError, TypeError, ValueError, IndexError):
                continue
        out.append({"outline": [put(p) for p in pts], "height_in": height,
                    "railing": [r for r in deck.get("railing") or [] if isinstance(r, dict)],
                    "stairs": [s_ for s_ in deck.get("stairs") or []
                               if isinstance(s_, dict) and isinstance(s_.get("edge"), int) and 0 <= s_["edge"] < len(pts)],
                    "furniture": furniture})
    return out


def others(deck: dict) -> list[dict]:
    return [o for o in deck.get("others") or [] if isinstance(o, dict) and len(o.get("outline") or []) >= 3]


def inside(p, poly) -> bool:
    x, y, hit = p[0], p[1], False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def against(outline, i: int, polys, near: float = NEAR_FT) -> bool:
    """Whether one of polys stands against edge i of outline: just outside it, somewhere along it."""
    n = len(outline)
    a, b = outline[i], outline[(i + 1) % n]
    ln = math.dist(a, b)
    if ln < 1e-6 or not polys:
        return False
    nx, ny = -(b[1] - a[1]) / ln, (b[0] - a[0]) / ln
    m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    if inside((m[0] + nx * 0.05, m[1] + ny * 0.05), outline):
        nx, ny = -nx, -ny
    for k in (0.1, 0.3, 0.5, 0.7, 0.9):
        p = (a[0] + (b[0] - a[0]) * k + nx * near, a[1] + (b[1] - a[1]) * k + ny * near)
        if any(inside(p, poly) for poly in polys):
            return True
    return False


def railed(other: dict) -> set[int]:
    out = set()
    for r in other.get("railing") or []:
        out |= {e for e in r.get("edges") or [] if isinstance(e, int)}
    return out


def key_points(deck: dict, placement: dict, rail_ft: float) -> list[tuple[float, float, float]]:
    """What must show of the other decks, in the wall frame (camera.deck_points'): each floor's corners, its feet on
    the ground, its railing's top where it has one, and the feet of its stairs."""
    from .describe import Frame

    found = others(deck)
    if not found:
        return []
    f, x0 = Frame(deck), placement["x_ft"]
    pts = []
    for o in found:
        y = o["height_in"] / 12
        floor = [f.map(p) for p in o["outline"]]
        for x, z in floor:
            pts += [(x + x0, y, z), (x + x0, 0.0, z)]
            if railed(o):
                pts.append((x + x0, y + rail_ft, z))
        for p in stair_feet(o):
            q = f.map(p)
            pts.append((q[0] + x0, 0.0, q[1]))
    return pts


def stair_feet(other: dict) -> list[tuple[float, float]]:
    """Where an other deck's stairs reach the ground, in the main deck's frame: the two far corners of each flight."""
    out, pts = [], other["outline"]
    n = len(pts)
    for s in other["stairs"]:
        try:
            a, b = pts[s["edge"]], pts[(s["edge"] + 1) % n]
            ln, run = math.dist(a, b), float(s.get("risers", 7)) * RISER_RUN_FT
            nx, ny = -(b[1] - a[1]) / ln, (b[0] - a[0]) / ln
            if inside(((a[0] + b[0]) / 2 + nx * 0.05, (a[1] + b[1]) / 2 + ny * 0.05), pts):
                nx, ny = -nx, -ny
            for k in (float(s["from"]), float(s["from"]) + float(s["width"])):
                out.append((a[0] + (b[0] - a[0]) * k / ln + nx * run, a[1] + (b[1] - a[1]) * k / ln + ny * run))
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
    return out


def names(deck: dict) -> list[str]:
    """What the plan and the prompt call each deck, the main one first: by its level when there are two at different
    heights, else by a letter."""
    found = others(deck)
    if len(found) == 1 and abs(found[0]["height_in"] - float(deck["height_in"])) >= 3:
        up = float(deck["height_in"]) > found[0]["height_in"]
        return ["UPPER DECK", "LOWER DECK"] if up else ["LOWER DECK", "UPPER DECK"]
    return [f"DECK {chr(65 + i)}" for i in range(len(found) + 1)]
