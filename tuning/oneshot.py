"""The deck built into the photo by the image model in one call (12-09), from pictures of it the 3D view drew:

  1  the photo (made wider first when it does not hold the deck: tuning/widen.py)
  2  the deck from the photo's camera, in the photo's frame -- which way it faces, not how large it is
  3-5 the deck from high up, from the front and from either side of the photo's camera -- what it is
  6  its plan from above, with its measurements and the house against it (plan_png)

The model sets the deck's size and exact place itself, by the plan's measurements against the photo's door: told to
keep picture 2's size, it had nothing to add (the user, 12-09), and the solved camera's distance is often off.
"""
from __future__ import annotations

import io
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import multideck, providers

MODEL = "gemini-nano-banana-3"
IMAGE_SIZE = "2K"
BACKDROP = (236, 236, 236)  # behind the 3D view's transparent pictures
VIEW_SIZE = (1600, 1000)
VIEW_TURNS = (("front", 0.0), ("left", -50.0), ("right", 50.0))  # degrees round the deck from the photo's camera
VIEW_UP_DEG, VIEW_FAR_FT, VIEW_FOV_DEG = 28.0, 52.0, 42.0  # for a deck about 30 ft across; farther for a larger one
RISER_RUN_FT = 0.83  # camera.deck_points

PLACE = {
    "corner": ("Fit the deck to the house the way the plan shows: the two HOUSE SIDE edges lie against the house's "
               "walls, with the house's outside corner in the deck's notch, and the floor at the plan's height above "
               "the ground."),
    "wall": ("Fit the deck to the house the way the plan shows: the HOUSE SIDE edge lies flat against the house's "
             "wall over its whole length, and the floor at the plan's height above the ground."),
    "ground": ("The deck stands by itself on the open ground, clear of the buildings, trees and fences, and its floor "
               "at the plan's height above the ground."),
}
PROMPT_NAME = "deck-build-v10"  # as the answers and the records name PROMPT, whichever PLACE it carries
PROMPT = (Path(__file__).resolve().parent / "prompts" / f"{PROMPT_NAME}.txt").read_text()  # the file is the prompt, to the character


# More decks than one (tuning/multideck.py): its own prompt, the stair and the railing named only when the drawing has
# them, and each deck named with its height. One deck keeps PROMPT to the character.
MULTI_PROMPT_NAME = "deck-build-multi-v3"  # v1 with each deck's size named. v2 (12-30) told the model not to take the decks' sizes against each
#                                            other from image 2: it took them from it all the same (widen.gentler)
MULTI_PROMPT = (Path(__file__).resolve().parent / "prompts" / f"{MULTI_PROMPT_NAME}.txt").read_text()
ONE_FLOOR = ("the floor at the plan's height above the ground.", "its floor at the plan's height above the ground.")
EACH_FLOOR = "each floor at the height the plan marks on it above the ground."


def _across(deck: dict) -> str:
    """A deck's size in words: its two sides for a rectangle, else what it measures across each way."""
    pts = [(float(p[0]), float(p[1])) for p in deck["outline"]]
    sides = [math.dist(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]
    if len(pts) == 4 and abs(sides[0] - sides[2]) < 0.05 and abs(sides[1] - sides[3]) < 0.05:
        a, b = max(sides[:2]), min(sides[:2])
        return f"{_ft(a)} by {_ft(b)}"
    a, b = pts[0], pts[1]
    t = math.atan2(b[1] - a[1], b[0] - a[0])
    us = [p[0] * math.cos(t) + p[1] * math.sin(t) for p in pts]
    vs = [-p[0] * math.sin(t) + p[1] * math.cos(t) for p in pts]
    w, h = sorted((max(us) - min(us), max(vs) - min(vs)), reverse=True)
    return f"about {_ft(w)} by {_ft(h)} across"


def prompt_name(deck: dict) -> str:
    """The name of the prompt prompt() makes for this deck, as the answers and the records carry it."""
    return MULTI_PROMPT_NAME if multideck.others(deck) else PROMPT_NAME


def house_edges(deck: dict) -> list[int]:
    from .describe import _edge_no

    return sorted({_edge_no(e) for e in (deck.get("ledger") or []) + (deck.get("house") or [])})


def kind(deck: dict, ground: bool) -> str:
    """How the deck meets the house: "ground" (it does not), "corner" (two edges, round a corner) or "wall"."""
    return "ground" if ground else "corner" if len(house_edges(deck)) >= 2 else "wall"


def railed_edges(deck: dict, house: list[int] | None = None) -> set[int]:
    """The edges the deck has a railing along: those the design names, but for the ones against the house (`house`:
    those edges when they are not house_edges')."""
    railed = set()
    for r in deck.get("railing") or []:
        railed |= set(r.get("edges") or [])
    return railed - set(house_edges(deck) if house is None else house)


NO_RAILING = (" This deck has NO railing: all of its edges are open. Draw no railing, guard rail, railing posts, balusters, "
              "glass panels or cables along any edge of it.")


def prompt(deck: dict, ground: bool = False) -> str:
    """The prompt for this deck. A railing is named only for a deck that has one: named for one that has none, the
    model drew one round it (12-10)."""
    k = kind(deck, ground)
    railed = bool(railed_edges(deck))
    found = multideck.others(deck)
    if found:
        place = PLACE[k]
        for one in ONE_FLOOR:
            place = place.replace(one, EACH_FLOOR)
        names = multideck.names(deck)
        levels = "; ".join(
            f"the {name}, {_across(d)}, its floor {_ft(float(d['height_in']) / 12)} above the ground"
            + (", with a railing" if r else ", with no railing")
            for name, d, r in zip(names, [deck, *found], [railed, *(bool(multideck.railed(o)) for o in found)]))
        any_rail = railed or any(multideck.railed(o) for o in found)
        stair = bool(deck.get("stairs")) or any(o["stairs"] for o in found)
        return MULTI_PROMPT.format(
            place=place, house_in_plan="" if k == "ground" else " and where the house stands against it",
            count=len(found) + 1, levels=levels,
            stair_where=", where its stair comes down" if stair else "", stair_seen=", the stair" if stair else "",
            stair_as=", the stair where image 2 has it" if stair else "", stair_part=" the stair" if stair else "",
            stair_foot=" and the foot of the stair" if stair else "",
            no_stair="" if stair else " This design has NO stair: build no stair or steps anywhere.",
            railing_seen=", the railing" if any_rail else "", railing_part=" the railing," if any_rail else "",
            no_railing="" if any_rail else NO_RAILING.replace("This deck has", "The deck has"))
    return PROMPT.format(place=PLACE[k], house_in_plan="" if k == "ground" else " and where the house stands against it",
                         railing_seen=", the railing" if railed else "",
                         railing_part=" the railing," if railed else "", no_railing="" if railed else NO_RAILING)


def view_cameras(deck: dict, engine: dict) -> list[dict]:
    """The high views for the 3D view to draw, [{name, camera, width, height}], each camera in the engine's deck frame
    (outline feet, z up) like analyze's: round the deck's middle from the side the photo's camera stands on."""
    found = multideck.others(deck)
    pts = [*deck["outline"], *(p for o in found for p in o["outline"])]  # the drawing's other decks show in them too
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    c = [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2,
         max(float(deck["height_in"]), *(o["height_in"] for o in found)) / 12 if found else float(deck["height_in"]) / 12]
    far = VIEW_FAR_FT * max(1.0, math.hypot(max(xs) - min(xs), max(ys) - min(ys)) / 37.0)
    base = math.atan2(engine["eye"][1] - c[1], engine["eye"][0] - c[0])
    up = math.radians(VIEW_UP_DEG)
    out = []
    for name, turn in VIEW_TURNS:
        a = base + math.radians(turn)
        eye = [c[0] + far * math.cos(up) * math.cos(a), c[1] + far * math.cos(up) * math.sin(a), c[2] + far * math.sin(up)]
        out.append({"name": name, "width": VIEW_SIZE[0], "height": VIEW_SIZE[1],
                    "camera": {"projection": "perspective", "eye": [round(v, 4) for v in eye],
                               "target": [round(v, 4) for v in c], "up": [0, 0, 1], "fovDeg": VIEW_FOV_DEG}})
    return out


def on_backdrop(png: bytes, crop: bool = False) -> bytes:
    """One of the 3D view's transparent pictures on the plain backdrop, a JPEG; crop: cut to the deck with a margin."""
    im = Image.open(io.BytesIO(png)).convert("RGBA")
    bg = Image.new("RGB", im.size, BACKDROP)
    bg.paste(im, (0, 0), im)
    box = im.getchannel("A").getbbox()
    if crop and box:
        m = 60
        bg = bg.crop((max(0, box[0] - m), max(0, box[1] - m), min(im.width, box[2] + m), min(im.height, box[3] + m)))
    buf = io.BytesIO()
    bg.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def _font(n: int):
    for path in ("/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, n)
        except OSError:
            pass
    try:
        return ImageFont.load_default(n)
    except TypeError:  # an older Pillow: its small bitmap font
        return ImageFont.load_default()


def _ft(v: float) -> str:
    f, i = int(v), round((v - int(v)) * 12)
    if i == 12:
        f, i = f + 1, 0
    return f"{f} ft" + (f" {i} in" if i else "")


def _inside(p, poly) -> bool:
    x, y, hit = p[0], p[1], False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def plan_png(deck: dict, main_edge: int | None = None, toward: tuple[float, float] | None = None,
             turn_only: bool = False):
    """The deck from above, a PNG: its outline with each edge's length, the stairs, the railing, what stands on it,
    and the house against its house edges. main_edge (a house edge) runs across the top, the yard at the bottom;
    with no house, toward (the photo's camera, in outline feet) is at the bottom. turn_only: the angle the outline is
    turned by, for the tests."""
    out = [(float(p[0]), float(p[1])) for p in deck["outline"]]
    n = len(out)
    cx, cy = sum(p[0] for p in out) / n, sum(p[1] for p in out) / n
    house = house_edges(deck) if toward is None or main_edge is not None else []

    def rot(p, t):  # to screen feet: u right, v down
        x, y = p[0] - cx, p[1] - cy
        return x * math.cos(t) + y * math.sin(t), -(-x * math.sin(t) + y * math.cos(t))

    t = 0.0
    if house:
        e = main_edge if main_edge in house else house[0]
        a, b = out[e], out[(e + 1) % n]
        t = math.atan2(b[1] - a[1], b[0] - a[0])
        # the house, which lies off the deck across that edge, to the top (the edge of a notch lies near the
        # outline's middle: which side of the middle it is on says nothing)
        m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        nx, ny = -(b[1] - a[1]), b[0] - a[0]
        ln = math.hypot(nx, ny) or 1.0
        probe = (m[0] + nx / ln * 0.05, m[1] + ny / ln * 0.05)
        if _inside(probe, out):
            probe = (m[0] - nx / ln * 0.05, m[1] - ny / ln * 0.05)
        if rot(probe, t)[1] > rot(m, t)[1]:
            t += math.pi
    elif toward is not None:
        t = math.atan2(toward[1] - cy, toward[0] - cx) + math.pi / 2  # the camera's side down
    if turn_only:
        return t
    found = multideck.others(deck)  # the drawing's other decks, in this outline's feet
    scr = [rot(p, t) for p in out] + [rot(p, t) for o in found for p in [*o["outline"], *multideck.stair_feet(o)]]
    u0, u1 = min(p[0] for p in scr), max(p[0] for p in scr)
    v0, v1 = min(p[1] for p in scr), max(p[1] for p in scr)
    s = max(18, min(40, int(1150 / max(u1 - u0, v1 - v0))))
    side, top, bot = 460, 260, 420

    def px(p):
        u, v = rot(p, t)
        return side + (u - u0) * s, top + (v - v0) * s

    im = Image.new("RGB", (int(side * 2 + (u1 - u0) * s), int(top + (v1 - v0) * s + bot)), (250, 250, 250))
    d = ImageDraw.Draw(im)
    big, mid, small = _font(32), _font(25), _font(21)
    pts = [px(p) for p in out]
    red = (150, 30, 25)
    hp = [pts[i] for i in house] + [pts[(i + 1) % n] for i in house]
    inner = next((p for p in hp if hp.count(p) > 1), None)
    if inner and len(house) == 2:  # the house fills the notch, its outside corner at the deck's inner corner
        far = [p for p in hp if p != inner]
        ex = 4 * s
        xs, ys = [inner[0]] + [p[0] for p in far], [inner[1]] + [p[1] for p in far]
        x_out = min(xs) - ex if inner[0] > min(xs) + 1 else max(xs) + ex
        y_out = min(ys) - ex if inner[1] > min(ys) + 1 else max(ys) + ex
        box = [min(inner[0], x_out), min(inner[1], y_out), max(inner[0], x_out), max(inner[1], y_out)]
        d.rectangle(box, fill=(240, 200, 196))
        d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2 - 20), "HOUSE", font=big, fill=red, anchor="mm")
        d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2 + 40), "its outside corner fits\ninto the deck's notch",
               font=mid, fill=red, anchor="mm", align="center")
    elif house:  # along one wall (or several not meeting at a notch): the house as a band behind each house edge
        for i in house:
            pa, pb = pts[i], pts[(i + 1) % n]
            ln = math.dist(pa, pb)
            nx, ny = -(pb[1] - pa[1]) / ln, (pb[0] - pa[0]) / ln
            if _inside(((pa[0] + pb[0]) / 2 + nx * 6, (pa[1] + pb[1]) / 2 + ny * 6), pts):
                nx, ny = -nx, -ny
            ux, uy = (pb[0] - pa[0]) / ln, (pb[1] - pa[1]) / ln
            q = [(pa[0] - ux * 3 * s, pa[1] - uy * 3 * s), (pb[0] + ux * 3 * s, pb[1] + uy * 3 * s)]
            q += [(q[1][0] + nx * 4 * s, q[1][1] + ny * 4 * s), (q[0][0] + nx * 4 * s, q[0][1] + ny * 4 * s)]
            d.polygon(q, fill=(240, 200, 196))
            d.text(((q[0][0] + q[2][0]) / 2, (q[0][1] + q[2][1]) / 2), "HOUSE", font=big, fill=red, anchor="mm")
    d.polygon(pts, fill=(214, 186, 150))
    d.line(pts + [pts[0]], fill=(60, 50, 40), width=3)
    for o in found:
        op = [px(p) for p in o["outline"]]
        d.polygon(op, fill=(196, 170, 138))
        d.line(op + [op[0]], fill=(60, 50, 40), width=3)
    railed = railed_edges(deck, house)  # a plan of a deck with none says nothing of a railing
    stairs = {}
    for st in deck.get("stairs") or []:
        stairs.setdefault(st["edge"], []).append(st)
    for i in range(n):
        pa, pb = pts[i], pts[(i + 1) % n]
        ln_ft = math.dist(out[i], out[(i + 1) % n])
        if ln_ft < 1e-6:
            continue
        ux, uy = (pb[0] - pa[0]) / (ln_ft * s), (pb[1] - pa[1]) / (ln_ft * s)
        mx, my = (pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2
        nx, ny = -uy, ux
        if _inside((mx + nx * 6, my + ny * 6), pts):
            nx, ny = -nx, -ny
        horiz = abs(uy) < 0.5
        side_anchor = "lm" if nx > 0 else "rm"
        if i in house:
            d.line([pa, pb], fill=(200, 60, 50), width=12)
            d.text((mx, my + ny * 40) if horiz else (mx + nx * 16, my), f"HOUSE SIDE {_ft(ln_ft)}" + ("\nno railing" if railed else ""),
                   font=small, fill=red, anchor="mm" if horiz else side_anchor, align="center")
            continue
        gaps = sorted((st["from"] * s, (st["from"] + st["width"]) * s) for st in stairs.get(i, []))
        if i in railed:
            at = 0.0
            for g0, g1 in gaps + [(ln_ft * s, ln_ft * s)]:
                if g0 > at:
                    d.line([(pa[0] + ux * at, pa[1] + uy * at), (pa[0] + ux * g0, pa[1] + uy * g0)], fill=(20, 20, 20), width=9)
                at = max(at, g1)
        for st in stairs.get(i, []):
            g0, g1, run = st["from"] * s, (st["from"] + st["width"]) * s, st.get("risers", 7) * RISER_RUN_FT * s
            q = [(pa[0] + ux * g0, pa[1] + uy * g0), (pa[0] + ux * g1, pa[1] + uy * g1)]
            q += [(q[1][0] + nx * run, q[1][1] + ny * run), (q[0][0] + nx * run, q[0][1] + ny * run)]
            d.polygon(q, fill=(226, 204, 172), outline=(60, 50, 40))
            for k in range(1, st.get("risers", 7)):
                w = k * run / st.get("risers", 7)
                d.line([(q[0][0] + nx * w, q[0][1] + ny * w), (q[1][0] + nx * w, q[1][1] + ny * w)], fill=(120, 100, 80), width=2)
            d.text(((q[2][0] + q[3][0]) / 2 + nx * 20, (q[2][1] + q[3][1]) / 2 + ny * 30),
                   f"STAIR {_ft(st['width'])} wide,\ndown to the ground", font=small, fill=(40, 40, 40),
                   anchor="mm" if horiz else side_anchor, align="center")
        label = _ft(ln_ft) + (" edge" if gaps else "")
        bx, by = mx, my
        k = -1 if gaps else 1  # an edge with a stair: its length inside the deck, clear of the stair
        d.text((bx + nx * 34 * k, by + ny * 34 * k) if horiz else (bx + nx * 20 * k, by), label, font=mid,
               fill=(20, 20, 20), anchor="mm" if horiz else (side_anchor if k > 0 else ("rm" if nx > 0 else "lm")))
    polys = [out] + [[tuple(p) for p in o["outline"]] for o in found]
    for j, o in enumerate(found, 1):  # each other deck: its railing, its stairs, and the edges no deck stands against
        oo, op, orail = polys[j], [px(p) for p in o["outline"]], multideck.railed(o)
        m = len(oo)
        ostairs = {}
        for st in o["stairs"]:
            ostairs.setdefault(st["edge"], []).append(st)
        for i in range(m):
            pa, pb = op[i], op[(i + 1) % m]
            ln_ft = math.dist(oo[i], oo[(i + 1) % m])
            if ln_ft < 1e-6:
                continue
            ux, uy = (pb[0] - pa[0]) / (ln_ft * s), (pb[1] - pa[1]) / (ln_ft * s)
            mx, my = (pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2
            nx, ny = -uy, ux
            if _inside((mx + nx * 6, my + ny * 6), op):
                nx, ny = -nx, -ny
            horiz = abs(uy) < 0.5
            side_anchor = "lm" if nx > 0 else "rm"
            gaps = sorted((st["from"] * s, (st["from"] + st["width"]) * s) for st in ostairs.get(i, []))
            if i in orail:
                at = 0.0
                for g0, g1 in gaps + [(ln_ft * s, ln_ft * s)]:
                    if g0 > at:
                        d.line([(pa[0] + ux * at, pa[1] + uy * at), (pa[0] + ux * g0, pa[1] + uy * g0)], fill=(20, 20, 20), width=9)
                    at = max(at, g1)
            for st in ostairs.get(i, []):
                g0, g1, run = st["from"] * s, (st["from"] + st["width"]) * s, st.get("risers", 7) * RISER_RUN_FT * s
                q = [(pa[0] + ux * g0, pa[1] + uy * g0), (pa[0] + ux * g1, pa[1] + uy * g1)]
                q += [(q[1][0] + nx * run, q[1][1] + ny * run), (q[0][0] + nx * run, q[0][1] + ny * run)]
                d.polygon(q, fill=(226, 204, 172), outline=(60, 50, 40))
                for k in range(1, st.get("risers", 7)):
                    w = k * run / st.get("risers", 7)
                    d.line([(q[0][0] + nx * w, q[0][1] + ny * w), (q[1][0] + nx * w, q[1][1] + ny * w)], fill=(120, 100, 80), width=2)
                d.text(((q[2][0] + q[3][0]) / 2 + nx * 20, (q[2][1] + q[3][1]) / 2 + ny * 30),
                       f"STAIR {_ft(st['width'])} wide,\ndown to the ground", font=small, fill=(40, 40, 40),
                       anchor="mm" if horiz else side_anchor, align="center")
            if multideck.against(oo, i, polys[:j] + polys[j + 1:]):
                continue  # the deck it stands against has this side measured, or this one's length says it
            k = -1 if gaps else 1
            d.text((mx + nx * 34 * k, my + ny * 34 * k) if horiz else (mx + nx * 20 * k, my),
                   _ft(ln_ft) + (" edge" if gaps else ""), font=mid, fill=(20, 20, 20),
                   anchor="mm" if horiz else (side_anchor if k > 0 else ("rm" if nx > 0 else "lm")))
    if found:  # each deck's name and its floor's height, on it
        any_rail = bool(railed) or any(multideck.railed(o) for o in found)
        for name, poly, dk, has in zip(multideck.names(deck), polys, [deck, *found],
                                       [bool(railed), *(bool(multideck.railed(o)) for o in found)]):
            c = px((sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)))
            d.text((c[0], c[1] - 22), name, font=big, fill=(20, 20, 20), anchor="mm")
            d.text((c[0], c[1] + 20), f"floor {_ft(float(dk['height_in']) / 12)} above the ground"
                   + ("\nno railing" if any_rail and not has else ""), font=small, fill=(20, 20, 20), anchor="ma", align="center")
    for f in [*(deck.get("furniture") or []), *(f for o in found for f in o["furniture"])]:
        try:
            c = px(f["center"])
            turned = 45 < abs(math.degrees(t) + float(f.get("angle", 0))) % 180 < 135
            w, dp = (f["depth"], f["width"]) if turned else (f["width"], f["depth"])
        except (KeyError, TypeError, ValueError):
            continue
        tub = "tub" in str(f.get("kind", ""))
        d.rectangle([c[0] - w * s / 2, c[1] - dp * s / 2, c[0] + w * s / 2, c[1] + dp * s / 2],
                    fill=(170, 215, 230) if tub else (70, 70, 74), outline=(40, 40, 40), width=3)
        name = str(f.get("kind", "")).replace("_rect", "").replace("_round", "").replace("_", " ")
        d.text(c, f"{name.upper()}\n{_ft(f['width'])} x {_ft(f['depth'])}" if tub else name, font=small,
               fill=(20, 20, 20) if tub else "white", anchor="mm", align="center")
    d.text((im.width / 2, 60), f"DECK PLAN, seen from above. {len(found) + 1} decks, each floor's height marked on it."
           if found else f"DECK PLAN, seen from above. Floor {_ft(float(deck['height_in']) / 12)} above the ground.",
           font=big, fill=(20, 20, 20), anchor="mm")
    d.text((im.width / 2, im.height - 90), "YARD (the camera's side)", font=big, fill=(60, 110, 60), anchor="mm")
    if railed or any(multideck.railed(o) for o in found):
        d.text((im.width / 2, im.height - 40), "thick black line = railing", font=mid, fill=(20, 20, 20), anchor="mm")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def parts(photo: bytes, deck_view: bytes, views: dict[str, bytes], plan: bytes, text: str) -> list:
    """The call's parts: the prompt, then the six pictures in its order. views: {"front", "left", "right"} -> bytes."""
    return [text, ("photo", photo), ("deck-orientation", deck_view),
            *((f"deck-{name}", views[name]) for name, _ in VIEW_TURNS), ("deck-plan", plan)]


def build(model: str, call: list, size: tuple[int, int]) -> bytes:
    """The photo with the deck built in it, at the photo's size (one image call). providers.ProviderError."""
    image, _ = providers.gemini(model, call, size, IMAGE_SIZE)
    image = providers.fit_aspect(image, size)
    im = Image.open(io.BytesIO(image)).convert("RGB")
    if im.size != tuple(size):
        im = im.resize(tuple(size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue()
