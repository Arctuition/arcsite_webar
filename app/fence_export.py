"""Write a FenceModel as a USDZ with every finish as a material variant, and as a GLB per finish.

The USDZ follows Apple's baseball glove sample (Quick Look gallery, glove_baseball_mtl_variant.usdz): the default
prim has a "Material" variant set, and each variant binds the meshes to that variant's material. AR Quick Look shows
the variants in its menu and switches between them in place. Its default selection is the finish chosen on the page.

Beside it a "Height" variant set (first, so the menu lists it first) scales the geometry vertically from the ground to
each height: the model's heights are all one vertical stretch of the same parts, so this is exactly the fence built
at that height, at no cost in file size. The scale is authored only inside the variants (a value outside them would
be stronger and win). Quick Look's menu skips options whose names start with a digit, hence HEIGHT_NAMES, and it
ignores visibility switched by a variant, so heights can't be separate meshes shown in turn.
"""

from __future__ import annotations

import json
import struct
import tempfile
from pathlib import Path

import numpy as np
from pxr import Gf, Kind, Sdf, Usd, UsdGeom, UsdShade, UsdUtils, Vt

from .fence import FINISHES, HEIGHT_NAMES, FenceModel, finish_textures
from .gltf import ARRAY_BUFFER, CHUNK_BIN, CHUNK_JSON, ELEMENT_ARRAY_BUFFER, FLOAT, GLB_MAGIC, GLB_VERSION, UNSIGNED_INT
from .usdz import _srgb_to_linear

VARIANT_SET = "Material"  # the name Apple's sample uses
HEIGHT_SET = "Height"


def _texture(stage, mat_path: str, name: str, file: str, st_reader, color_space: str, out: str, out_type,
             scale=None, bias=None):
    tex = UsdShade.Shader.Define(stage, f"{mat_path}/{name}")
    tex.CreateIdAttr("UsdUVTexture")
    tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(file)
    tex.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(st_reader.ConnectableAPI(), "result")
    tex.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
    tex.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
    tex.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set(color_space)
    if scale is not None:
        tex.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(*scale))
        tex.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(*bias))
    tex.CreateOutput(out, out_type)
    return tex


def _define_material(stage: Usd.Stage, path: str, finish_id: str, tex_dir: Path) -> UsdShade.Material:
    finish = FINISHES[finish_id]
    material = UsdShade.Material.Define(stage, path)
    surface = UsdShade.Shader.Define(stage, f"{path}/PreviewSurface")
    surface.CreateIdAttr("UsdPreviewSurface")
    surface.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    material.CreateSurfaceOutput().ConnectToSource(surface.ConnectableAPI(), "surface")
    if not finish.textured:
        surface.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(
            Gf.Vec3f(*(_srgb_to_linear(c) for c in finish.color)))
        surface.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(finish.roughness)
        return material

    st_input = material.CreateInput("frame:stPrimvarName", Sdf.ValueTypeNames.Token)
    st_input.Set("st")
    reader = UsdShade.Shader.Define(stage, f"{path}/StReader")
    reader.CreateIdAttr("UsdPrimvarReader_float2")
    reader.CreateInput("varname", Sdf.ValueTypeNames.Token).ConnectToSource(st_input)
    reader.CreateOutput("result", Sdf.ValueTypeNames.Float2)

    files = {}
    for key, data in finish_textures(finish_id).items():
        name = f"{finish_id.lower()}_{key}.jpg" if key == "base" else f"wood_{key}.jpg"  # shared maps written once
        (tex_dir / name).write_bytes(data)
        files[key] = f"0/{name}"
    base = _texture(stage, path, "BaseColor", files["base"], reader, "sRGB", "rgb", Sdf.ValueTypeNames.Float3)
    rough = _texture(stage, path, "Roughness", files["roughness"], reader, "raw", "r", Sdf.ValueTypeNames.Float)
    normal = _texture(stage, path, "Normal", files["normal"], reader, "raw", "rgb", Sdf.ValueTypeNames.Float3,
                      scale=(2, 2, 2, 1), bias=(-1, -1, -1, 0))
    surface.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(base.ConnectableAPI(), "rgb")
    surface.CreateInput("roughness", Sdf.ValueTypeNames.Float).ConnectToSource(rough.ConnectableAPI(), "r")
    surface.CreateInput("normal", Sdf.ValueTypeNames.Normal3f).ConnectToSource(normal.ConnectableAPI(), "rgb")
    return material


def _define_mesh(stage: Usd.Stage, path: str, mesh) -> UsdGeom.Mesh:
    points = Vt.Vec3fArray.FromNumpy(mesh.positions.astype(np.float32))
    usd = UsdGeom.Mesh.Define(stage, path)
    usd.CreatePointsAttr(points)
    usd.CreateFaceVertexCountsAttr(Vt.IntArray([3] * len(mesh.triangles)))
    usd.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(mesh.triangles.astype(np.int32).ravel()))
    usd.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(mesh.normals.astype(np.float32)))
    usd.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
    st = UsdGeom.PrimvarsAPI(usd).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex)
    st.Set(Vt.Vec2fArray.FromNumpy(mesh.uvs.astype(np.float32)))
    usd.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    usd.CreateDoubleSidedAttr(False)
    usd.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
    return usd


def write_fence_usdz(model: FenceModel, out_path: Path, default_finish: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        usdc_path = Path(tmp) / "fence.usdc"
        tex_dir = Path(tmp) / "0"  # where the ARKit packager puts dependencies anyway
        tex_dir.mkdir()
        stage = Usd.Stage.CreateNew(str(usdc_path))
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
        UsdGeom.SetStageMetersPerUnit(stage, 1.0)

        root = UsdGeom.Xform.Define(stage, "/Fence")
        prim = root.GetPrim()
        stage.SetDefaultPrim(prim)
        Usd.ModelAPI(prim).SetKind(Kind.Tokens.component)
        prim.CreateAttribute("preliminary:anchoring:type", Sdf.ValueTypeNames.Token, custom=False).Set("plane")
        prim.CreateAttribute("preliminary:planeAnchoring:alignment", Sdf.ValueTypeNames.Token, custom=False).Set(
            "horizontal")

        materials = {f: _define_material(stage, f"/Fence/Materials/{f}", f, tex_dir) for f in model.finishes}
        geom = UsdGeom.Xform.Define(stage, "/Fence/Geom")
        meshes = [_define_mesh(stage, f"/Fence/Geom/{name}", mesh) for name, mesh in model.parts.items()]
        for mesh in meshes:
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim())

        heights = prim.GetVariantSets().AddVariantSet(HEIGHT_SET)
        for height_ft, name in HEIGHT_NAMES.items():
            heights.AddVariant(name)
            heights.SetVariantSelection(name)
            with heights.GetVariantEditContext():
                geom.AddScaleOp().Set(Gf.Vec3f(1.0, height_ft / model.height_ft, 1.0))
        heights.SetVariantSelection(HEIGHT_NAMES[round(model.height_ft)])

        variants = prim.GetVariantSets().AddVariantSet(VARIANT_SET)
        for finish in model.finishes:
            variants.AddVariant(finish)
            variants.SetVariantSelection(finish)
            with variants.GetVariantEditContext():
                for mesh in meshes:
                    UsdShade.MaterialBindingAPI(mesh.GetPrim()).Bind(materials[finish])
        variants.SetVariantSelection(default_finish)

        stage.GetRootLayer().Save()
        if not UsdUtils.CreateNewARKitUsdzPackage(Sdf.AssetPath(str(usdc_path)), str(out_path)):
            raise RuntimeError("USDZ packaging failed")


def write_fence_glb(model: FenceModel, out_path: Path, finish_id: str) -> None:
    """One finish: every part shares its material. UVs flip to glTF's top-left origin."""
    finish = FINISHES[finish_id]
    blob = bytearray()
    views, accessors, meshes = [], [], []

    def add_view(data: bytes, target: int | None = None) -> int:
        while len(blob) % 4:
            blob.append(0)
        view = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)}
        if target:
            view["target"] = target
        views.append(view)
        blob.extend(data)
        return len(views) - 1

    def add_accessor(array: np.ndarray, target: int, kind: str, component: int, bounds: bool = False) -> int:
        accessor = {"bufferView": add_view(array.tobytes(), target), "componentType": component,
                    "count": len(array), "type": kind}
        if bounds:
            accessor["min"], accessor["max"] = array.min(axis=0).tolist(), array.max(axis=0).tolist()
        accessors.append(accessor)
        return len(accessors) - 1

    pbr = {"metallicFactor": 0.0, "roughnessFactor": finish.roughness}
    gltf_extra = {}
    material = {"name": finish.id, "pbrMetallicRoughness": pbr}
    if finish.textured:
        maps = finish_textures(finish_id)
        images = [{"bufferView": add_view(maps["base"]), "mimeType": "image/jpeg"},
                  {"bufferView": add_view(_metal_rough(maps["roughness"])), "mimeType": "image/jpeg"},
                  {"bufferView": add_view(maps["normal"]), "mimeType": "image/jpeg"}]
        gltf_extra = {"images": images, "samplers": [{"wrapS": 10497, "wrapT": 10497}],
                      "textures": [{"sampler": 0, "source": i} for i in range(3)]}
        pbr.update(baseColorTexture={"index": 0}, metallicRoughnessTexture={"index": 1}, roughnessFactor=1.0)
        material["normalTexture"] = {"index": 2}
    else:
        pbr["baseColorFactor"] = [*(_srgb_to_linear(c) for c in finish.color), 1.0]

    for name, mesh in model.parts.items():
        uvs = mesh.uvs.astype(np.float32).copy()
        uvs[:, 1] = 1.0 - uvs[:, 1]
        meshes.append({"name": name, "primitives": [{
            "attributes": {"POSITION": add_accessor(mesh.positions.astype(np.float32), ARRAY_BUFFER, "VEC3", FLOAT, True),
                           "NORMAL": add_accessor(mesh.normals.astype(np.float32), ARRAY_BUFFER, "VEC3", FLOAT),
                           "TEXCOORD_0": add_accessor(uvs, ARRAY_BUFFER, "VEC2", FLOAT)},
            "indices": add_accessor(mesh.triangles.astype(np.uint32).ravel(), ELEMENT_ARRAY_BUFFER, "SCALAR",
                                    UNSIGNED_INT),
            "material": 0,
        }]})

    gltf = {
        "asset": {"version": "2.0", "generator": "fence-ar"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "Fence", "children": list(range(1, len(meshes) + 1))}]
                 + [{"name": m["name"], "mesh": i} for i, m in enumerate(meshes)],
        "meshes": meshes,
        "materials": [material],
        **gltf_extra,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    json_chunk = json.dumps(gltf, separators=(",", ":")).encode()
    json_chunk += b" " * (-len(json_chunk) % 4)
    bin_chunk = bytes(blob) + b"\0" * (-len(blob) % 4)
    total = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(
        struct.pack("<III", GLB_MAGIC, GLB_VERSION, total)
        + struct.pack("<II", len(json_chunk), CHUNK_JSON) + json_chunk
        + struct.pack("<II", len(bin_chunk), CHUNK_BIN) + bin_chunk
    )


def _metal_rough(roughness_jpeg: bytes) -> bytes:
    """glTF reads roughness from G and metalness from B: the gray roughness map in G, no metal."""
    import io

    from PIL import Image
    rough = Image.open(io.BytesIO(roughness_jpeg)).convert("L")
    zero = Image.new("L", rough.size, 0)
    buf = io.BytesIO()
    Image.merge("RGB", (zero, rough, zero)).save(buf, "JPEG", quality=92)
    return buf.getvalue()
