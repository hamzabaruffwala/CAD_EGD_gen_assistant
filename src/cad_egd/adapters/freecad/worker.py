"""FreeCAD worker: runs INSIDE FreeCAD's own Python, never imported by the cad_egd package.

    <FreeCAD>/bin/python.exe -I worker.py <op> <request.json> <reply.json>

Standard library + FreeCAD only (no cad_egd imports), so it works whatever Python the package runs on.
Every op writes ``{"ok": true, ...}`` or ``{"ok": false, "error": "..."}`` to the reply file.

Ops
  build        plan (numeric part plan from PartSpec.plan()) -> STEP + STL + FCStd, plus measurements
  measure      STEP / FCStd / STL -> bounding box, volume, area, cylindrical and conical faces
  project      STEP / FCStd + view frames -> hidden-line-removed 2D polylines per view (TechDraw.projectEx)
  read_shapes  STEP / FCStd -> one entry per solid / part object with its bounding box (assembly reading)
  read_props   FCStd -> document metadata used as part properties
  write_props  FCStd <- part properties (stored in the document's Meta map)
"""

import json
import math
import os
import sys
import traceback

_BIN = os.path.dirname(os.path.abspath(sys.executable))
for _p in (_BIN, os.path.join(os.path.dirname(_BIN), "lib"), os.path.join(os.path.dirname(_BIN), "Mod")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.append(_p)

import FreeCAD  # noqa: E402  (path set above)
import Part  # noqa: E402

V = FreeCAD.Vector
EPS = 1e-6
META_PREFIX = "cad_egd_"


# ------------------------------------------------------------------------------------------- geometry
def rrect_wire(w, ln, r, z, cx=0.0, cy=0.0):
    """Closed rounded-rectangle wire in the plane z, centred on (cx, cy); r <= 0 gives sharp corners."""
    x0, x1, y0, y1 = cx - w / 2, cx + w / 2, cy - ln / 2, cy + ln / 2
    if r <= EPS:
        return Part.makePolygon([V(x0, y0, z), V(x1, y0, z), V(x1, y1, z), V(x0, y1, z), V(x0, y0, z)])
    r = min(r, w / 2 - EPS, ln / 2 - EPS)
    s45 = math.sqrt(0.5)
    edges = [
        Part.LineSegment(V(x0 + r, y0, z), V(x1 - r, y0, z)).toShape(),
        Part.Arc(V(x1 - r, y0, z), V(x1 - r + r * s45, y0 + r - r * s45, z), V(x1, y0 + r, z)).toShape(),
        Part.LineSegment(V(x1, y0 + r, z), V(x1, y1 - r, z)).toShape(),
        Part.Arc(V(x1, y1 - r, z), V(x1 - r + r * s45, y1 - r + r * s45, z), V(x1 - r, y1, z)).toShape(),
        Part.LineSegment(V(x1 - r, y1, z), V(x0 + r, y1, z)).toShape(),
        Part.Arc(V(x0 + r, y1, z), V(x0 + r - r * s45, y1 - r + r * s45, z), V(x0, y1 - r, z)).toShape(),
        Part.LineSegment(V(x0, y1 - r, z), V(x0, y0 + r, z)).toShape(),
        Part.Arc(V(x0, y0 + r, z), V(x0 + r - r * s45, y0 + r - r * s45, z), V(x0 + r, y0, z)).toShape(),
    ]
    return Part.Wire(edges)


def circle_wire(d, z, cx=0.0, cy=0.0):
    return Part.Wire([Part.makeCircle(d / 2, V(cx, cy, z), V(0, 0, 1))])


def prism_rrect(w, ln, r, z0, z1, cx=0.0, cy=0.0):
    return Part.Face(rrect_wire(w, ln, r, z0, cx, cy)).extrude(V(0, 0, z1 - z0))


def cyl(d, z0, z1, x, y):
    return Part.makeCylinder(d / 2, z1 - z0, V(x, y, z0), V(0, 0, 1))


def cone(d0, d1, z0, z1, x, y):
    return Part.makeCone(d0 / 2, d1 / 2, z1 - z0, V(x, y, z0), V(0, 0, 1))


def make_base(b):
    h = b.get("thickness") if b["type"] == "plate" else b.get("height")
    cb, ct = b.get("bottom_chamfer", 0.0), b.get("top_chamfer", 0.0)
    if b["type"] == "plate":
        w, ln, r = b["width"], b["depth"], b.get("corner_radius", 0.0)

        def wire(inset, z):
            ri = r - inset if r > EPS else 0.0
            if r > EPS:
                ri = max(ri, 0.05)
            return rrect_wire(w - 2 * inset, ln - 2 * inset, ri, z)
    else:
        dia = b["diameter"]

        def wire(inset, z):
            return circle_wire(dia - 2 * inset, z)
    if cb <= EPS and ct <= EPS:
        return Part.Face(wire(0, 0)).extrude(V(0, 0, h))
    levels = []
    if cb > EPS:
        levels.append(wire(cb, 0.0))
    levels.append(wire(0, cb))
    levels.append(wire(0, h - ct))
    if ct > EPS:
        levels.append(wire(ct, h))
    return Part.makeLoft(levels, True, True)


def hole_tool(f, h, x, y, extra=0.0):
    """Cutting tools for one hole; ``extra`` lengthens THRU holes past bosses on either face."""
    d = f["diameter"]
    z0 = -1.0 - extra if f.get("thru") else h - f["depth"]
    parts = [cyl(d, z0, h + 1.0 + (extra if f.get("thru") else 0.0), x, y)]
    cs = f.get("countersink")
    if cs:
        big, ang = cs["diameter"], cs.get("angle", 90.0)
        t = math.tan(math.radians(ang / 2))
        hc = (big - d) / 2 / t
        zh = h - cs.get("recess", 0.0)
        ext = 0.5
        parts.append(cone(d, big + 2 * ext * t, zh - hc, zh + ext, x, y))
        if cs.get("recess", 0.0) > EPS:
            parts.append(cyl(big, zh, h + 1.0, x, y))
    cb = f.get("counterbore")
    if cb:
        parts.append(cyl(cb["diameter"], h - cb["depth"], h + 1.0, x, y))
    li = f.get("lead_in", 0.0)
    if li > EPS:
        parts.append(cone(d, d + 2 * li + 1.0, h - li, h + 0.5, x, y))
    return parts


def build_shape(plan):
    b = plan["base"]
    h = b.get("thickness") if b["type"] == "plate" else b.get("height")
    shape = make_base(b)
    adds, cuts = [], []
    extra = max([f["height"] for f in plan["features"] if f["type"] == "boss"] or [0.0])
    for f in plan["features"]:
        for x, y in f["positions"]:
            if f["type"] == "boss":
                z0, z1 = (h, h + f["height"]) if f["face"] == "top" else (-f["height"], 0.0)
                adds.append(cyl(f["diameter"], z0, z1, x, y))
                continue
            if f["type"] == "hole":
                tools = hole_tool(f, h, x, y, extra)
            else:  # pocket
                z0 = -1.0 - extra if f.get("thru") else h - f["depth"]
                z1 = h + 1.0 + (extra if f.get("thru") else 0.0)
                tools = [prism_rrect(f["width"], f["length"], f.get("corner_radius", 0.0), z0, z1, x, y)]
            if f["face"] == "bottom":
                tools = [t.mirror(V(0, 0, h / 2), V(0, 0, 1)) for t in tools]
            cuts += tools
    if adds:
        shape = shape.fuse(adds)
    if cuts:
        shape = shape.cut(cuts)
    shape = shape.removeSplitter()
    if len(shape.Solids) == 1:
        shape = shape.Solids[0]
    return shape


# ------------------------------------------------------------------------------------------- loading
def load_shape(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".step", ".stp", ".brep", ".brp", ".iges", ".igs"):
        s = Part.Shape()
        s.read(path)
        return s
    if ext == ".fcstd":
        doc = FreeCAD.openDocument(path)
        shapes = [o.Shape for o in _top_part_objects(doc)]
        if not shapes:
            raise ValueError("no part objects with shapes in " + path)
        return shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)
    raise ValueError("unsupported file type " + ext)


def _top_part_objects(doc):
    out = []
    for o in doc.Objects:
        if not hasattr(o, "Shape") or o.Shape.isNull() or not o.Shape.Solids:
            continue
        if any(hasattr(p, "Shape") and p.TypeId != "App::Part" for p in o.InList):
            continue  # consumed by another feature (e.g. a boolean's input)
        out.append(o)
    return out


def bbox_of(s):
    bb = s.BoundBox
    return [[bb.XMin, bb.YMin, bb.ZMin], [bb.XMax, bb.YMax, bb.ZMax]]


def measure_shape(s):
    cyls, cones = {}, {}
    for face in s.Faces:
        surf = face.Surface
        kind = type(surf).__name__
        if kind == "Cylinder":
            a, c = surf.Axis, surf.Center
            # project the centre onto the plane z = 0 along the axis when it is vertical
            vertical = abs(abs(a.z) - 1) < 1e-6
            key = (round(surf.Radius, 4), round(c.x, 3), round(c.y, 3), vertical) if vertical else (
                round(surf.Radius, 4), round(c.x, 3), round(c.y, 3), round(c.z, 3), round(a.x, 3), round(a.y, 3), round(a.z, 3))
            bb = face.BoundBox
            e = cyls.setdefault(key, {"radius": surf.Radius, "x": c.x, "y": c.y, "z": c.z, "axis": [a.x, a.y, a.z],
                                      "vertical": vertical, "zmin": bb.ZMin, "zmax": bb.ZMax, "area": 0.0, "faces": 0})
            e["zmin"], e["zmax"] = min(e["zmin"], bb.ZMin), max(e["zmax"], bb.ZMax)
            e["area"] += face.Area
            e["faces"] += 1
        elif kind == "Cone":
            a, c = surf.Axis, surf.Center
            bb = face.BoundBox
            key = (round(c.x, 3), round(c.y, 3), round(math.degrees(surf.SemiAngle), 2))
            e = cones.setdefault(key, {"x": c.x, "y": c.y, "axis": [a.x, a.y, a.z],
                                       "half_angle": math.degrees(surf.SemiAngle), "zmin": bb.ZMin, "zmax": bb.ZMax,
                                       "dmax": max(bb.XLength, bb.YLength)})
            e["zmin"], e["zmax"] = min(e["zmin"], bb.ZMin), max(e["zmax"], bb.ZMax)
            e["dmax"] = max(e["dmax"], bb.XLength, bb.YLength)
    return {
        "bbox": bbox_of(s), "volume": s.Volume, "area": s.Area, "solids": len(s.Solids), "valid": s.isValid(),
        "closed": all(sol.isClosed() for sol in s.Solids) if s.Solids else False,
        "cylinders": list(cyls.values()), "cones": list(cones.values()),
    }


def write_mesh(s, path, deflection=0.02):
    try:
        import MeshPart
        m = MeshPart.meshFromShape(Shape=s, LinearDeflection=deflection, AngularDeflection=0.1, Relative=False)
    except Exception:  # pragma: no cover - MeshPart missing
        import Mesh
        m = Mesh.Mesh(s.tessellate(deflection))
    m.write(path)
    return {"facets": m.CountFacets, "points": m.CountPoints}


# ------------------------------------------------------------------------------------------- ops
def op_build(req):
    plan, out_dir, stem = req["plan"], req["out_dir"], req["stem"]
    os.makedirs(out_dir, exist_ok=True)
    s = build_shape(plan)
    if not s.isValid():
        raise ValueError("the built solid is not valid (check overlapping features)")
    files = {}
    files["step"] = os.path.join(out_dir, stem + ".step")
    s.exportStep(files["step"])
    files["stl"] = os.path.join(out_dir, stem + ".stl")
    mesh = write_mesh(s, files["stl"], req.get("stl_deflection", 0.02))
    files["fcstd"] = os.path.join(out_dir, stem + ".FCStd")
    doc = FreeCAD.newDocument("part")
    obj = doc.addObject("Part::Feature", "Part")
    obj.Shape = s
    obj.Label = plan.get("name") or stem
    meta = dict(doc.Meta)
    for k, v in (req.get("props") or {}).items():
        meta[META_PREFIX + k] = str(v)
    doc.Meta = meta
    doc.Comment = "Generated by cad-egd part build from a part spec"
    doc.saveAs(files["fcstd"])
    FreeCAD.closeDocument(doc.Name)
    return {"files": files, "mesh": mesh, "measure": measure_shape(s)}


def op_measure(req):
    path = req["path"]
    if path.lower().endswith(".stl"):
        import Mesh
        m = Mesh.Mesh(path)
        bb = m.BoundBox
        return {"measure": {"bbox": [[bb.XMin, bb.YMin, bb.ZMin], [bb.XMax, bb.YMax, bb.ZMax]], "volume": m.Volume,
                            "area": m.Area, "solids": 1 if m.isSolid() else 0, "valid": m.isSolid(),
                            "closed": m.isSolid(), "cylinders": [], "cones": []}}
    return {"measure": measure_shape(load_shape(path))}


def _frame_matrix(right, up, toward):
    m = FreeCAD.Matrix()
    (m.A11, m.A12, m.A13), (m.A21, m.A22, m.A23), (m.A31, m.A32, m.A33) = right, up, toward
    return m


def _polylines(shape, deflection):
    out = []
    if shape is None or shape.isNull():
        return out
    for e in shape.Edges:
        try:
            pts = e.discretize(Deflection=deflection)
        except Exception:
            pts = [e.Vertexes[0].Point, e.Vertexes[-1].Point] if e.Vertexes else []
        if len(pts) >= 2:
            out.append([[round(p.x, 4), round(p.y, 4)] for p in pts])
    return out


def op_project(req):
    import TechDraw
    s = load_shape(req["path"])
    defl = req.get("deflection", 0.05)
    views = {}
    for v in req["views"]:
        t = s.copy()
        t.transformShape(_frame_matrix(v["right"], v["up"], v["toward"]), False)
        r = TechDraw.projectEx(t, V(0, 0, 1))
        # projectEx -> [visible hard, smooth, seam, outline, iso, hidden hard, smooth, seam, outline, iso]
        vis = _polylines(r[0], defl) + _polylines(r[3], defl)
        smooth = _polylines(r[1], defl)
        hidden = _polylines(r[5], defl) + _polylines(r[8], defl)
        xs = [p[0] for pl in vis + smooth for p in pl] or [0.0]
        ys = [p[1] for pl in vis + smooth for p in pl] or [0.0]
        views[v["name"]] = {"visible": vis, "smooth": smooth, "hidden": hidden,
                            "bbox": [[min(xs), min(ys)], [max(xs), max(ys)]]}
    return {"views": views}


def op_read_shapes(req):
    path = req["path"]
    out = []
    if path.lower().endswith(".fcstd"):
        doc = FreeCAD.openDocument(path)
        for o in _top_part_objects(doc):
            out.append({"name": o.Label, "file": path, "bbox": bbox_of(o.Shape)})
    else:
        s = load_shape(path)
        for i, sol in enumerate(s.Solids or [s], start=1):
            out.append({"name": f"Solid {i}", "file": path, "bbox": bbox_of(sol)})
    return {"shapes": out}


def op_read_props(req):
    doc = FreeCAD.openDocument(req["path"])
    props = {k[len(META_PREFIX):]: v for k, v in dict(doc.Meta).items() if k.startswith(META_PREFIX)}
    objs = _top_part_objects(doc)
    if not props.get("title") and objs:
        props["title"] = objs[0].Label
    return {"props": props}


def op_write_props(req):
    doc = FreeCAD.openDocument(req["path"])
    meta = dict(doc.Meta)
    for k, v in req["props"].items():
        meta[META_PREFIX + k] = str(v)
    doc.Meta = meta
    if req["props"].get("title"):
        objs = _top_part_objects(doc)
        if objs:
            objs[0].Label = req["props"]["title"]
    doc.save()
    return {}


OPS = {"build": op_build, "measure": op_measure, "project": op_project, "read_shapes": op_read_shapes,
       "read_props": op_read_props, "write_props": op_write_props}


def main(argv):
    op, req_path, rep_path = argv[1], argv[2], argv[3]
    try:
        with open(req_path, encoding="utf-8") as f:
            req = json.load(f)
        reply = OPS[op](req)
        reply["ok"] = True
        reply["freecad_version"] = ".".join(FreeCAD.Version()[:3])
    except Exception as exc:  # report every failure as JSON so the caller can show it
        reply = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()}
    with open(rep_path, "w", encoding="utf-8") as f:
        json.dump(reply, f)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
