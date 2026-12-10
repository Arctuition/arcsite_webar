"""Fence models for the Fence AR preview: the iOS app's panel and post models laid out along straight runs.

The parts are the ones the iOS app's AR fence assembles (arcsite_ios Classes/ARFence/FenceModels, copied to
assets/fence): a panel 6 ft wide and 3 ft tall that is stretched to the fence height and, so that a run ends on a
post, narrowed a little to divide the run evenly; and a post that takes the panel's height scale (as
ARFenceSceneBuilder does: it stands a little above the panels). Panels run post centre to post centre.

A fence is one section (the smallest unit: a panel between two posts, to judge the look up close) or the whole fence around a rectangular
yard. Each fence type comes in several finishes; the USDZ carries them all as a "Material" variant set, and every
height as a "Height" variant set beside it, which AR Quick Look offers in its own menu (like Apple's baseball glove
sample), and each finish gets a GLB of its own for <model-viewer> and Scene Viewer, which have no such menu.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
from pxr import Usd, UsdGeom

FT = 0.3048
ASSETS = Path(__file__).resolve().parent.parent / "assets" / "fence"
PANEL_WIDTH_FT = 6  # the panels' own width; a run gets as many panels as it needs to keep them at most this wide
SECTION_PANELS = 1  # a section: the smallest unit, one panel between two posts
HEIGHTS_FT = (4, 5, 6, 8)
# Height variant names in the USDZ, shown under "Height" in AR Quick Look's menu. Quick Look leaves out options whose
# names start with a digit ("4ft"), and USD keeps a variant set's options in alphabetical order, so the names start
# with a letter and sort by height (one-digit heights only).
HEIGHT_NAMES = {4: "H4ft", 5: "H5ft", 6: "H6ft", 8: "H8ft"}
TEXTURE_SIZE = 1024


# ---------- parts ----------

@dataclass
class Mesh:
    """An indexed triangle mesh; each vertex has one normal and one UV (USD orientation: v up)."""
    positions: np.ndarray  # (n, 3) meters
    normals: np.ndarray  # (n, 3)
    uvs: np.ndarray  # (n, 2)
    triangles: np.ndarray  # (m, 3) vertex indices, counter-clockwise seen from outside

    @staticmethod
    def concat(meshes: list["Mesh"]) -> "Mesh":
        offsets = np.cumsum([0] + [len(m.positions) for m in meshes[:-1]])
        return Mesh(np.concatenate([m.positions for m in meshes]), np.concatenate([m.normals for m in meshes]),
                    np.concatenate([m.uvs for m in meshes]),
                    np.concatenate([m.triangles + o for m, o in zip(meshes, offsets)]))

    def transformed(self, linear: np.ndarray, offset: np.ndarray) -> "Mesh":
        """p -> linear @ p + offset; normals by the inverse transpose, so non-uniform scales keep them right."""
        normals = self.normals @ np.linalg.inv(linear)  # == (inv(linear).T @ n.T).T
        normals /= np.linalg.norm(normals, axis=1, keepdims=True).clip(1e-12)
        triangles = self.triangles if np.linalg.det(linear) > 0 else self.triangles[:, ::-1]
        return Mesh(self.positions @ linear.T + offset, normals, self.uvs, triangles)


def _face_varying(primvar: UsdGeom.Primvar, counts, indices) -> np.ndarray | None:
    """A primvar's value at every face-vertex, whatever its interpolation."""
    if not primvar or not primvar.HasValue():
        return None
    values = np.asarray(primvar.ComputeFlattened(), dtype=np.float64)
    interp = primvar.GetInterpolation()
    if interp == UsdGeom.Tokens.faceVarying:
        return values
    if interp in (UsdGeom.Tokens.vertex, UsdGeom.Tokens.varying):
        return values[indices]
    if interp == UsdGeom.Tokens.uniform:
        return np.repeat(values, counts, axis=0)
    return np.repeat(values[:1], len(indices), axis=0)  # constant


@lru_cache(maxsize=None)
def load_part(path: Path) -> Mesh:
    """The one mesh of a part's USDZ in its stage's frame (meters, +Y up), triangulated."""
    stage = Usd.Stage.Open(str(path))
    prim = next(p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh))
    mesh = UsdGeom.Mesh(prim)
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
    indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
    points = np.asarray(mesh.GetPointsAttr().Get(), dtype=np.float64)

    primvars = UsdGeom.PrimvarsAPI(prim)
    normals = _face_varying(primvars.GetPrimvar("normals"), counts, indices)
    if normals is None:
        normals = _face_varying(UsdGeom.Primvar(mesh.GetNormalsAttr()), counts, indices)
    uv_var = next((v for v in primvars.GetPrimvars() if v.GetTypeName().role == "TextureCoordinate"), None)
    uvs = _face_varying(uv_var, counts, indices)

    # Fan-triangulate every face into consecutive face-vertex triples
    corner = []
    start = 0
    for n in counts:
        for k in range(1, n - 1):
            corner += (start, start + k, start + k + 1)
        start += n
    corner = np.asarray(corner)
    if mesh.GetOrientationAttr().Get() == UsdGeom.Tokens.leftHanded:
        corner = corner.reshape(-1, 3)[:, ::-1].ravel()

    # Face-vertices that agree on position, normal and UV become one vertex
    attrs = np.hstack([points[indices], normals, uvs]).round(6)
    unique, first, inverse = np.unique(attrs, axis=0, return_index=True, return_inverse=True)
    xf = np.asarray(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default()))  # row vectors
    linear, offset = xf[:3, :3].T, xf[3, :3]
    part = Mesh(points[indices][first], normals[first], uvs[first], inverse.ravel()[corner].reshape(-1, 3))
    return part.transformed(linear, offset)


@dataclass(frozen=True)
class FenceType:
    id: str
    title: str
    folder: str  # under assets/fence
    finishes: tuple[str, ...]  # finish ids, the first one the default

    def part(self, name: str) -> Mesh:
        return load_part(ASSETS / self.folder / f"{name}.usdz")


FENCE_TYPES = {
    "wood": FenceType("wood", "Wood Privacy", "wood_cedar_privacy", ("Cedar", "Pine", "Redwood", "Weathered", "Walnut")),
    "vinyl": FenceType("vinyl", "Vinyl Privacy", "vinyl_privacy", ("White", "Almond", "Tan", "Gray")),
}


# ---------- finishes ----------

@dataclass(frozen=True)
class Finish:
    """A material for every part of a fence. Its id is also its variant name, which AR Quick Look's menu shows as it
    is (USD allows no spaces), so the page shows the same word."""
    id: str
    title: str
    swatch: str  # CSS color for the page's chip
    roughness: float = 0.8
    color: tuple[float, float, float] | None = None  # sRGB 0-1, for a plain colour (vinyl)
    textured: bool = False  # wood: base colour, roughness and normal maps on the panels' texture atlas


FINISHES = {f.id: f for f in (
    Finish("Cedar", "Cedar", "#c99a6b", textured=True),
    Finish("Pine", "Pine", "#d6c79a", textured=True),
    Finish("Redwood", "Redwood", "#7a3420", textured=True),
    Finish("Weathered", "Weathered", "#8e8a82", textured=True),
    Finish("Walnut", "Walnut", "#52382a", textured=True),
    Finish("White", "White", "#f2f2ef", roughness=0.35, color=(0.94, 0.94, 0.92)),
    Finish("Almond", "Almond", "#e4d8bf", roughness=0.35, color=(0.89, 0.85, 0.75)),
    Finish("Tan", "Tan", "#c9b48f", roughness=0.35, color=(0.79, 0.71, 0.56)),
    Finish("Gray", "Gray", "#a7a7a2", roughness=0.35, color=(0.65, 0.65, 0.63)),
)}

# The wood panels' texture atlas, as the iOS models pack it (panel and post use the same one)
WOOD_TEXTURES = {"base": "wood_wood_fence_BaseColor.png", "roughness": "wood_wood_fence_Roughness.png",
                 "normal": "wood_wood_fence_Normal.png"}


def _usdz_image(usdz: Path, name: str) -> Image.Image:
    import zipfile
    with zipfile.ZipFile(usdz) as z:
        member = next(n for n in z.namelist() if n.endswith("/" + name) or n == name)
        return Image.open(io.BytesIO(z.read(member))).convert("RGB")


def _stain(img: Image.Image, kind: str) -> Image.Image:
    """Cedar recoloured as a stain: the grain kept, the colour moved."""
    a = np.asarray(img, dtype=np.float32) / 255.0
    lum = (a @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32))[..., None]
    if kind == "Redwood":  # a semi-transparent red-brown stain: darker, redder
        out = a * np.array([0.62, 0.33, 0.24]) * (0.85 + 0.15 * lum)
    elif kind == "Walnut":  # a dark solid-colour stain with the grain still showing
        out = (0.35 * a + 0.65 * lum) * np.array([0.45, 0.31, 0.22])
    elif kind == "Weathered":  # cedar left to weather: silvery gray
        out = 0.15 * a + 0.85 * (0.22 + 0.50 * lum) * np.array([0.92, 0.92, 0.90])
    elif kind == "Pine":  # pressure-treated pine keeps a faint green cast
        out = a * np.array([0.93, 0.95, 0.84])
    else:
        out = a
    return Image.fromarray((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8))


@lru_cache(maxsize=None)
def finish_textures(finish_id: str) -> dict[str, bytes]:
    """JPEG maps of a textured finish: base (sRGB), roughness (gray) and normal (tangent space, +Y up)."""
    cedar = ASSETS / "wood_cedar_privacy" / "panel.usdz"
    if finish_id == "Pine":
        base = _stain(_usdz_image(ASSETS / "wood_pine_privacy" / "panel.usdz", "panel_BaseColor.png"), "Pine")
    else:
        base = _stain(_usdz_image(cedar, WOOD_TEXTURES["base"]), finish_id)
    maps = {"base": base, "roughness": _usdz_image(cedar, WOOD_TEXTURES["roughness"]).convert("L"),
            "normal": _usdz_image(cedar, WOOD_TEXTURES["normal"])}
    out = {}
    for key, img in maps.items():
        buf = io.BytesIO()
        img.resize((TEXTURE_SIZE, TEXTURE_SIZE), Image.LANCZOS).save(buf, "JPEG", quality=88 if key == "base" else 92)
        out[key] = buf.getvalue()
    return out


# ---------- layout ----------

@dataclass
class FenceModel:
    parts: dict[str, Mesh]  # "panel", "post"
    finishes: tuple[str, ...]
    panels: int
    posts: int
    length_ft: float  # fence along all runs
    runs: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)  # plan (x, z), feet
    height_ft: float = 6.0  # every part is stretched vertically, from the ground, to this height

    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        pts = np.concatenate([m.positions for m in self.parts.values()])
        return pts.min(axis=0), pts.max(axis=0)


def fence_runs(layout: str, width_ft: float, depth_ft: float) -> tuple[list, bool]:
    """Straight runs in plan (x right, z toward the viewer, feet), centred on the origin, and whether they close."""
    if layout == "section":
        half = SECTION_PANELS * PANEL_WIDTH_FT / 2
        return [((-half, 0.0), (half, 0.0))], False
    w, d = width_ft / 2, depth_ft / 2
    corners = [(-w, d), (w, d), (w, -d), (-w, -d)]  # the front (toward the viewer) first; panels' +z faces out
    return [(corners[i], corners[(i + 1) % 4]) for i in range(4)], True


def build_fence(fence_type: str, layout: str, width_ft: float, depth_ft: float, height_ft: float) -> FenceModel:
    kind = FENCE_TYPES[fence_type]
    panel, post = kind.part("panel"), kind.part("post")
    p_lo, p_hi = panel.positions.min(axis=0), panel.positions.max(axis=0)
    q_lo = post.positions.min(axis=0)
    hs = height_ft * FT / (p_hi[1] - p_lo[1])  # the panel's own height is 3 ft

    runs, closed = fence_runs(layout, width_ft, depth_ft)
    panels, posts = [], []
    for k, ((x0, z0), (x1, z1)) in enumerate(runs):
        length = math.hypot(x1 - x0, z1 - z0)
        n = max(1, math.ceil(length / PANEL_WIDTH_FT - 1e-6))
        w = length * FT / n
        ux, uz = (x1 - x0) / length, (z1 - z0) / length
        # Local x along the run, y up, z = x cross y; for the front run the panels' z faces the viewer
        rot = np.array([[ux, 0, -uz], [0, 1, 0], [uz, 0, ux]], dtype=np.float64)
        origin = np.array([x0 * FT, 0.0, z0 * FT])
        ws = w / (p_hi[0] - p_lo[0])
        for i in range(n):
            scale = np.diag([ws, hs, 1.0])
            local = np.array([i * w - p_lo[0] * ws, -p_lo[1] * hs, 0.0])
            panels.append(panel.transformed(rot @ scale, rot @ local + origin))
        # A closed fence shares each corner post with the next run
        for i in range(0 if (k == 0 or not closed) else 1, n + (0 if closed and k == len(runs) - 1 else 1)):
            local = np.array([i * w, -q_lo[1] * hs, 0.0])
            posts.append(post.transformed(rot @ np.diag([1.0, hs, 1.0]), rot @ local + origin))

    length_ft = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in runs)
    return FenceModel({"panel": Mesh.concat(panels), "post": Mesh.concat(posts)}, kind.finishes,
                      len(panels), len(posts), length_ft, runs, height_ft)
