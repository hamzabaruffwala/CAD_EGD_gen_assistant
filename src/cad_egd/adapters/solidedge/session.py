"""Drive Solid Edge in the background: export a part's STL/STEP in millimetres, read what is in it.

Each `Session` starts its **own hidden** Solid Edge instance (``DispatchEx``, ``Visible = False``,
alerts off) and quits it afterwards, so a Solid Edge window the user has open is never touched and a
long-lived instance can't go unstable (docs/solid-edge-pitfalls.md: "a fresh instance per job,
retry ``Documents.Open`` once"). Nothing is saved over the opened document: exports go to a temp
folder first and are moved into place when they are complete.

**Units.** Solid Edge writes STL in the unit set in its own STL export options and records it in
``<name>.log`` (``Export Units:Inch``). The user's options are left alone: the export is read back,
scaled to millimetres when needed and written as a binary STL, and the log beside it is rewritten to
say millimetres, so tools that trust the log (the Solv3D app) read it right.

`app_factory` is the test seam (a fake application object).
"""

from __future__ import annotations

import re
import shutil
import struct
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from ...core.adapter import CadError
from ...printprep.stl import read_stl

UNIT_MM = {"inch": 25.4, "inches": 25.4, "in": 25.4, "millimeter": 1.0, "millimeters": 1.0, "mm": 1.0,
           "meter": 1000.0, "meters": 1000.0, "m": 1000.0, "centimeter": 10.0, "centimeters": 10.0, "cm": 10.0,
           "foot": 304.8, "feet": 304.8}
_UNITS = re.compile(r"Export Units\s*:\s*([A-Za-z]+)", re.I)


def _real_app():
    if sys.platform != "win32":
        raise CadError("Solid Edge only runs on Windows")
    try:
        import pythoncom  # type: ignore[import-not-found]
        import win32com.client  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - depends on the machine
        raise CadError("pywin32 is missing: pip install cad-egd-gen-assistant[solidedge]") from exc
    pythoncom.CoInitialize()
    try:
        return win32com.client.DispatchEx("SolidEdge.Application")
    except Exception as exc:  # pragma: no cover - depends on the machine
        raise CadError("could not start Solid Edge: is it installed and licensed?") from exc


app_factory = _real_app


@contextmanager
def session():
    """A hidden Solid Edge of our own, quit afterwards whatever happens."""
    app = app_factory()
    try:
        try:
            app.Visible = False
            app.DisplayAlerts = False
        except Exception:  # noqa: BLE001 - a fake or an older version
            pass
        yield app
    finally:
        try:
            app.Quit()
        except Exception:  # noqa: BLE001
            pass


def open_doc(app, path: Path, tries: int = 3):
    last = None
    for i in range(tries):
        try:
            return app.Documents.Open(str(path))
        except Exception as exc:  # noqa: BLE001 - the first Open after a start sometimes fails
            last = exc
            time.sleep(1.5 * (i + 1))
    raise CadError(f"Solid Edge could not open {path.name}: {last}")


def log_unit(log: Path) -> float:
    """Millimetres per unit of an STL, from Solid Edge's export log (1.0 when it doesn't say)."""
    try:
        m = _UNITS.search(log.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return 1.0
    return UNIT_MM.get(m.group(1).lower(), 1.0) if m else 1.0


def write_binary_stl(path: Path, mesh, scale: float = 1.0, header: str = "cad-egd: millimetres") -> None:
    v = [(x * scale, y * scale, z * scale) for x, y, z in mesh.vertices]
    out = bytearray(header.encode("ascii")[:80].ljust(80, b" "))
    out += struct.pack("<I", len(mesh.faces))
    for a, b, c in mesh.faces:
        (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = v[a], v[b], v[c]
        ux, uy, uz, wx, wy, wz = x2 - x1, y2 - y1, z2 - z1, x3 - x1, y3 - y1, z3 - z1
        n = (uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx)
        ln = (n[0] ** 2 + n[1] ** 2 + n[2] ** 2) ** 0.5 or 1.0
        out += struct.pack("<12fH", n[0] / ln, n[1] / ln, n[2] / ln, x1, y1, z1, x2, y2, z2, x3, y3, z3, 0)
    path.write_bytes(bytes(out))


def _range_mm(doc) -> list[float] | None:
    try:
        body = doc.Models.Item(1).Body
        lo, hi = body.GetRange()
        return [round((hi[i] - lo[i]) * 1000.0, 3) for i in range(3)]
    except Exception:  # noqa: BLE001 - no body yet, or a fake
        return None


def export(part: Path, stl: Path | None = None, step: Path | None = None) -> dict:
    """Export a Solid Edge document to STL (millimetres) and/or STEP. Returns what was written."""
    part = Path(part).resolve()
    if not part.is_file():
        raise CadError(f"{part} not found")
    if stl is None and step is None:
        raise CadError("nothing to export: give --stl and/or --step")
    res: dict = {"part": str(part), "written": []}
    with tempfile.TemporaryDirectory(prefix="cad-egd-se-") as tmp, session() as app:
        t = Path(tmp)
        doc = open_doc(app, part)
        try:
            res["size_mm"] = _range_mm(doc)
            if stl is not None:
                raw = t / (Path(stl).stem + ".stl")
                doc.SaveAs(str(raw))
                if not raw.is_file():
                    raise CadError("Solid Edge wrote no STL")
                log = raw.with_suffix(".log")
                scale = log_unit(log)
                mesh = read_stl(raw)
                dst = Path(stl).resolve()
                dst.parent.mkdir(parents=True, exist_ok=True)
                part_tmp = t / "out.stl"
                write_binary_stl(part_tmp, mesh, scale)
                shutil.move(str(part_tmp), dst)
                text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
                text = _UNITS.sub("Export Units:Millimeter", text) if text else "Export Units:Millimeter\n"
                dst.with_suffix(".log").write_text(
                    text + f"\nConverted to millimetres by cad-egd (x{scale:g}) from {part.name}\n", encoding="utf-8")
                lo, hi = mesh.bounds()
                res["stl"] = str(dst)
                res["converted_from_mm_per_unit"] = scale
                res["stl_size_mm"] = [round((hi[i] - lo[i]) * scale, 3) for i in range(3)]
                res["triangles"] = len(mesh.faces)
                res["written"].append(str(dst))
            if step is not None:
                raw = t / (Path(step).stem + ".stp")
                doc.SaveAs(str(raw))
                if not raw.is_file():
                    raise CadError("Solid Edge wrote no STEP")
                dst = Path(step).resolve()
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(raw), dst)
                res["step"] = str(dst)
                res["written"].append(str(dst))
        finally:
            try:
                doc.Close(False)
            except Exception:  # noqa: BLE001
                pass
    return res


def inspect(part: Path) -> dict:
    """What a part holds: its features (in order), named dimensions/variables and overall size."""
    part = Path(part).resolve()
    with session() as app:
        doc = open_doc(app, part)
        try:
            out: dict = {"part": str(part), "size_mm": _range_mm(doc), "features": [], "variables": []}
            try:
                fs = doc.DesignEdgebarFeatures
                for i in range(1, fs.Count + 1):
                    f = fs.Item(i)
                    out["features"].append({"name": f.Name, "suppressed": bool(getattr(f, "Suppress", False))})
            except Exception:  # noqa: BLE001
                pass
            out["variables"] = variables(doc)
            return out
        finally:
            try:
                doc.Close(False)
            except Exception:  # noqa: BLE001
                pass


def variables(doc) -> list[dict]:
    """Dimensions and variables by name with their value in mm (lengths) or degrees (angles)."""
    out = []
    try:
        vs = doc.Variables
        found = vs.Query("*", 0, 3, False)        # all names, dimensions and variables
    except Exception:  # noqa: BLE001
        return out
    try:
        n = found.Count
    except Exception:  # noqa: BLE001
        return out
    for i in range(1, n + 1):
        try:
            v = found.Item(i)
            name = getattr(v, "DisplayName", None) or v.Name
            val = float(v.Value)
            unit = getattr(v, "UnitsType", 1)
            if unit == 1:
                out.append({"name": name, "value": round(val * 1000.0, 4), "unit": "mm"})
            elif "angular" in name.lower() or "angle" in name.lower():
                out.append({"name": name, "value": round(val * 57.29577951308232, 4), "unit": "deg"})
            else:
                out.append({"name": name, "value": round(val, 6), "unit": ""})
        except Exception:  # noqa: BLE001
            continue
    return out


# ------------------------------------------------------------------------------------ drawings --

FRONT, TOP_FOLD, RIGHT_FOLD, ISO = 4, 1, 3, 9          # igFrontView, igFoldUp, igFoldRight, igTopFrontRightView
SCALES = [10, 5, 4, 2, 1.5, 1, 0.5, 0.25, 0.2, 0.1, 0.05, 0.02, 0.01]


def default_template() -> Path | None:
    import os
    base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Siemens"
    hits = sorted(base.glob("Solid Edge */Template/ISO Metric/iso metric draft.dft"))
    return hits[-1] if hits else None


def _size(v) -> tuple[float, float]:
    x1, y1, x2, y2 = v.Range()
    return x2 - x1, y2 - y1


def _move(v, minx: float, miny: float) -> None:
    x1, y1, _, _ = v.Range()
    ox, oy = v.GetOrigin()
    v.SetOrigin(ox + (minx - x1), oy + (miny - y1))


def _scale_text(s: float) -> str:
    return f"{s:g}:1" if s >= 1 else f"1:{1 / s:g}"


def parse_scale(s) -> float | None:
    """'2:1' -> 2, '1:2' -> 0.5, 1.5 -> 1.5; None/'' -> None."""
    if s in (None, ""):
        return None
    try:
        if isinstance(s, str) and ":" in s:
            a, b = s.split(":", 1)
            v = float(a) / float(b)
        else:
            v = float(s)
    except (ValueError, ZeroDivisionError):
        raise CadError(f"scale must look like 2:1, 1:2 or 1.5, not {s!r}") from None
    if v <= 0:
        raise CadError("scale must be more than 0")
    return v


def _layout(doc, link, area_w: float, area_h: float, gap: float = 0.025, size_mm=None, fixed: float | None = None):
    """Front, top (folded up), right (folded right) and an isometric view at the largest standard
    scale that fits the area; the views are aligned on their folds."""
    dvs = doc.ActiveSheet.DrawingViews
    front = dvs.AddPartView(link, FRONT, 1.0, 0.1, 0.1, 0)
    top = dvs.AddByFold(front, TOP_FOLD, 0.1, 0.3)
    right = dvs.AddByFold(front, RIGHT_FOLD, 0.3, 0.1)
    (fw, fh), (_, th), (rw, _) = _size(front), _size(top), _size(right)
    margin = 0.0
    if size_mm and all(size_mm):                     # a view's range has a fixed margin that doesn't scale
        x, y, z = (v / 1000.0 for v in size_mm)
        margin = max(0.0, min(fw - x, fh - z))
        fw, fh, th, rw = x, z, y, y
    g = gap + margin
    block = lambda s: ((fw + rw) * s * 1.45 + 3 * g, (fh + th) * s + 3 * g)               # noqa: E731  (iso ~ 0.45 more)
    scale = fixed or next((s for s in SCALES if block(s)[0] <= area_w and block(s)[1] <= area_h), SCALES[-1])
    for v in (front, top, right):
        if abs(v.ScaleFactor - scale) > 1e-9:
            v.ScaleFactor = scale
    x0, y0 = max(gap, (area_w - block(scale)[0]) / 2 + gap), max(gap * 2, (area_h - block(scale)[1]) / 2 + gap)
    _move(front, x0, y0)
    _move(top, x0, y0 + fh * scale + g)
    _move(right, x0 + fw * scale + g, y0)
    iso = dvs.AddPartView(link, ISO, scale, 0.1, 0.1, 0)
    iw, ih = _size(iso)
    _move(iso, min(x0 + (fw + rw) * scale + 2 * g, max(x0, area_w - iw)),
          max(y0, min(y0 + fh * scale + g, area_h - ih)))                       # stays inside the area
    return scale, (front, top, right, iso)


def drawing(part: Path, dft: Path, pdf: Path | None = None, template: Path | None = None,
            note: str = "", scale: str | float | None = None) -> dict:
    """Make `dft` from `part` (front/top/right/iso views at a standard scale, title, a note with
    the overall size and the named dimensions) or, when `dft` exists, update its views to the part
    as it is now. Writes `pdf` too when given. Placed dimensions are left to the person drawing."""
    part, dft = Path(part).resolve(), Path(dft).resolve()
    if not part.is_file():
        raise CadError(f"{part} not found")
    res: dict = {"part": str(part), "dft": str(dft), "written": []}
    info = inspect(part)
    with tempfile.TemporaryDirectory(prefix="cad-egd-se-") as tmp, session() as app:
        t = Path(tmp)
        work = t / dft.name
        if dft.is_file():
            shutil.copy2(dft, work)
            doc = open_doc(app, work)
            res["action"] = "updated"
            try:
                doc.UpdateAll(True)
            except Exception as exc:  # noqa: BLE001
                raise CadError(f"Solid Edge couldn't update the drawing's views: {exc}") from exc
        else:
            tpl = Path(template) if template else default_template()
            if tpl is None or not tpl.is_file():
                raise CadError("no Solid Edge drawing template found (ISO Metric draft)")
            doc = app.Documents.Add("SolidEdge.DraftDocument", str(tpl))
            res["action"] = "made"
            sheet = doc.ActiveSheet
            w, h = sheet.SheetSetup.SheetWidth, sheet.SheetSetup.SheetHeight
            link = doc.ModelLinks.Add(str(part))
            scale, _views = _layout(doc, link, w * 0.78, h * 0.82, size_mm=info.get("size_mm"), fixed=parse_scale(scale))
            res["scale"] = _scale_text(scale)
            size = info.get("size_mm")
            lines = [f"{part.stem.upper()}   SCALE {_scale_text(scale)}   DIMENSIONS IN MM"]
            if size:
                lines.append("OVERALL SIZE (FROM THE MODEL): " + " x ".join(f"{v:.2f}" for v in size) + " MM")
            named = [f"{v['name']} = {v['value']:g} {v['unit']}".strip() for v in info.get("variables", [])][:12]
            if named:
                lines.append("MODEL DIMENSIONS: " + ";  ".join(named))
            if note:
                lines.append(note)
            try:
                tb = sheet.TextBoxes.Add(0.03, h - 0.03, 0)
                tb.Text = "\r\n".join(lines)
            except Exception:  # noqa: BLE001 - a note is a nicety
                pass
            try:
                doc.SummaryInfo.Title = part.stem
            except Exception:  # noqa: BLE001
                pass
        try:
            doc.SaveAs(str(work))
            if pdf is not None:
                doc.SaveAs(str(t / "out.pdf"))
        finally:
            try:
                doc.Close(False)
            except Exception:  # noqa: BLE001
                pass
        dft.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(work), dft)
        res["written"].append(str(dft))
        if pdf is not None and (t / "out.pdf").is_file():
            pdf = Path(pdf).resolve()
            shutil.move(str(t / "out.pdf"), pdf)
            res["pdf"] = str(pdf)
            res["written"].append(str(pdf))
    res["size_mm"] = info.get("size_mm")
    return res


# ---------------------------------------------------------------------------------------- edits --
#
# `cad-egd se edit` applies a small, fixed set of operations (`cad-egd/se-edit@1`) to a copy of a
# part. It never writes over the part: the result goes to --out, and the app replaces the original
# only after the operator approves. Each op is checked (the volume must change the right way); an op
# that fails is reported and the rest still run, so the AI sees exactly what took.

EDIT_SCHEMA = "cad-egd/se-edit@1"
PLANES = {"top": 1, "right": 2, "front": 3}          # RefPlane_1 XY, RefPlane_2 YZ, RefPlane_3 XZ
OPS = ("set_dimension", "hole", "cut_rect", "pad_circle", "pad_rect", "delete")


def part_document(doc):
    """`doc` with Part.tlb's type info: the synchronous-model PMI dimensions are invisible to late binding."""
    if not hasattr(doc, "_oleobj_"):                   # not a COM object (tests)
        return doc
    try:
        import pythoncom
        import win32com.client
        tlb = next(Path(p) / "Part.tlb" for p in _program_dirs() if (Path(p) / "Part.tlb").is_file())
        a = pythoncom.LoadTypeLib(str(tlb)).GetLibAttr()
        win32com.client.gencache.EnsureModule(str(a[0]), a[1], a[3], a[4])
        return win32com.client.CastTo(doc, "PartDocument")
    except Exception:  # noqa: BLE001 - fall back to what late binding can do
        return doc


def _program_dirs() -> list[str]:
    import os
    base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Siemens"
    return [str(p) for p in sorted(base.glob("Solid Edge */Program"), reverse=True)]


def _body(doc) -> tuple[list[float], float]:
    b = doc.Models.Item(1).Body
    lo, hi = b.GetRange()
    return [round((hi[i] - lo[i]) * 1000, 3) for i in range(3)], round(b.Volume * 1e9, 2)


def _dims(doc) -> dict:
    """Named dimensions: synchronous parts keep them in PMI; ordered parts in Variables."""
    out = {}
    try:
        ds = part_document(doc).PMI.Dimensions
        for i in range(1, ds.Count + 1):
            d = ds.Item(i)
            out[str(d.VariableTableName)] = d
    except Exception:  # noqa: BLE001
        pass
    if not out:
        try:
            found = doc.Variables.Query("*", 0, 3, False)
            for i in range(1, found.Count + 1):
                v = found.Item(i)
                out[str(v.DisplayName)] = v
        except Exception:  # noqa: BLE001
            pass
    return out


def _to_si(name: str, value: float) -> float:
    return value * 3.141592653589793 / 180 if name.lower().startswith("angular") else value / 1000.0


def _from_si(name: str, value: float) -> float:
    return round(value * 180 / 3.141592653589793 if name.lower().startswith("angular") else value * 1000, 4)


def _profile(doc, plane: str):
    if plane not in PLANES:
        raise CadError(f"plane must be one of {', '.join(PLANES)}, not {plane!r}")
    ps = doc.ProfileSets.Add()
    return ps.Profiles.Add(doc.RefPlanes.Item(PLANES[plane]))


def _shape(prof, op: dict) -> None:
    mm = 1 / 1000.0
    x, y = float(op["x"]) * mm, float(op["y"]) * mm
    if op["op"] in ("hole", "pad_circle"):
        r = float(op["diameter"]) * mm / 2
        if r <= 0:
            raise CadError("diameter must be more than 0")
        prof.Circles2d.AddByCenterRadius(x, y, r)
    else:
        w, h = float(op["width"]) * mm, float(op["height"]) * mm
        if w <= 0 or h <= 0:
            raise CadError("width and height must be more than 0")
        ls = prof.Lines2d                                   # x, y is the rectangle's centre
        pts = [(x - w / 2, y - h / 2), (x + w / 2, y - h / 2), (x + w / 2, y + h / 2), (x - w / 2, y + h / 2)]
        lines = [ls.AddBy2Points(*pts[i], *pts[(i + 1) % 4]) for i in range(4)]
        rel = prof.Relations2d
        for i in range(4):
            rel.AddKeypoint(lines[i], 1, lines[(i + 1) % 4], 0)
    if prof.End(0) != 0:
        raise CadError("Solid Edge didn't accept the sketch")


def _last_feature(doc) -> str:
    fs = doc.DesignEdgebarFeatures
    names = [fs.Item(i).Name for i in range(1, fs.Count + 1)]
    return next((n for n in reversed(names) if not n.startswith("RefPlane")), "?")


NORMAL_AXIS = {"top": 2, "right": 0, "front": 1}       # the axis each plane faces along (Z, X, Y)


def _try_cut(doc, coll, plane, op: dict, side: int, depth: float | None):
    """One cut or pad; returns (feature or None, volume change). A call that raises may still have cut."""
    before = _body(doc)[1]
    prof = doc.ProfileSets.Add().Profiles.Add(plane)
    _shape(prof, op)
    f = None
    try:
        f = coll.AddThroughAll(prof, 1, side) if depth is None else coll.AddFinite(prof, 1, side, depth)
    except Exception:  # noqa: BLE001 - the volume decides
        pass
    return f, _body(doc)[1] - before


def _undo(doc, f) -> None:
    for x in (f,):
        try:
            if x is not None:
                x.Delete()
        except Exception:  # noqa: BLE001
            pass


def _through(doc, coll, op: dict) -> str:
    """A cut through everything. Solid Edge's through-all goes one way from its sketch plane, and a part can
    sit on both sides of that plane; so the sketch goes on a parallel plane just outside the part (each end,
    each direction tried) and the cut that removes the most is kept."""
    if op["plane"] not in PLANES:
        raise CadError(f"plane must be one of {', '.join(PLANES)}, not {op['plane']!r}")
    base = doc.RefPlanes.Item(PLANES[op["plane"]])
    lo, hi = doc.Models.Item(1).Body.GetRange()
    ax = NORMAL_AXIS[op["plane"]]
    tries = []
    for dist in (abs(lo[ax]) + 0.001, abs(hi[ax]) + 0.001):
        for normal in (1, 2):
            try:
                pl = doc.RefPlanes.AddParallelByDistance(base, dist, normal)
            except Exception:  # noqa: BLE001
                continue
            for side in (1, 2):
                f, dv = _try_cut(doc, coll, pl, op, side, None)
                if dv < -1e-3:
                    tries.append((-dv, dist, normal, side))
                    _undo(doc, f)
                    break
                _undo(doc, f)
            _undo(doc, pl)
    if not tries:
        raise CadError("it didn't remove any material: check x, y and the plane")
    removed, dist, normal, side = max(tries)
    pl = doc.RefPlanes.AddParallelByDistance(base, dist, normal)
    f, dv = _try_cut(doc, coll, pl, op, side, None)
    if dv > -1e-3:
        raise CadError("Solid Edge didn't make the cut again after trying it")
    return f"{f.Name if f is not None else _last_feature(doc)} through everything ({-dv:.1f} mm³ removed)"


def _last_feature(doc) -> str:
    fs = doc.DesignEdgebarFeatures
    names = [fs.Item(i).Name for i in range(1, fs.Count + 1)]
    return next((n for n in reversed(names) if not n.startswith("RefPlane")), "?")


def _extrude(doc, op: dict) -> str:
    """Cut or pad. A through cut goes through the whole part (see _through). A blind cut or pad starts on the
    plane itself; each side is tried and the first that changes the volume the right way is kept."""
    cut = op["op"] in ("hole", "cut_rect")
    model = doc.Models.Item(1)
    depth = op.get("depth")
    if depth in (None, "through") and cut:
        return _through(doc, model.ExtrudedCutouts, op)
    if not depth or float(depth) <= 0:
        raise CadError("depth (mm) is needed for a pad or a blind cut, and must be more than 0")
    if op["plane"] not in PLANES:
        raise CadError(f"plane must be one of {', '.join(PLANES)}, not {op['plane']!r}")
    coll = model.ExtrudedCutouts if cut else model.ExtrudedProtrusions
    plane = doc.RefPlanes.Item(PLANES[op["plane"]])
    for side in {"front": [2], "back": [1]}.get(op.get("side", ""), [2, 1]):
        f, dv = _try_cut(doc, coll, plane, op, side, float(depth) / 1000.0)
        if (dv < -1e-3) if cut else (dv > 1e-3):
            return f.Name if f is not None else _last_feature(doc)
        _undo(doc, f)
    raise CadError("it didn't " + ("remove" if cut else "add") + " any material on either side of the plane: check x, y, "
                   "the plane and the side")


def _apply(doc, op: dict) -> str:
    kind = op.get("op")
    if kind == "set_dimension":
        dims = _dims(doc)
        name = op.get("name", "")
        if name not in dims:
            raise CadError(f"no dimension named {name!r}; the part has {', '.join(dims) or 'none'}")
        for keep in op.get("lock") or []:
            if keep in dims:
                try:
                    dims[keep].Constraint = True
                except Exception:  # noqa: BLE001
                    pass
        d = dims[name]
        try:
            d.Constraint = True               # a synchronous dimension drives the geometry only when locked
        except Exception:  # noqa: BLE001
            pass
        want = _to_si(name, float(op["value"]))
        was = d.Value
        d.Value = want
        now = _dims(doc)[name].Value
        if abs(now - want) > 1e-7:
            raise CadError(f"Solid Edge kept {name} at {_from_si(name, now):g} (from {_from_si(name, was):g}): other dimensions "
                           "or the part's rules hold it; lock fewer dimensions or change another one")
        return f"{name} = {op['value']:g}"
    if kind in ("hole", "cut_rect", "pad_circle", "pad_rect"):
        return _extrude(doc, op)
    if kind == "delete":
        fs = doc.DesignEdgebarFeatures
        for i in range(1, fs.Count + 1):
            f = fs.Item(i)
            if f.Name == op.get("feature"):
                f.Delete()
                return f"deleted {op['feature']}"
        raise CadError(f"no feature named {op.get('feature')!r}")
    raise CadError(f"unknown op {kind!r}; use one of {', '.join(OPS)}")


def load_ops(path: Path) -> list[dict]:
    import json
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != EDIT_SCHEMA or not isinstance(data.get("ops"), list):
        raise CadError(f"{path} isn't a {EDIT_SCHEMA} file (a schema field and an ops list)")
    return data["ops"]


def edit(part: Path, ops: list[dict], out: Path, stl: Path | None = None, replace: bool = False) -> dict:
    """Apply `ops` to a copy of `part` and save it as `out`, optionally exporting a mm STL. `out` may be
    the part itself only with `replace` (the caller keeps the backup; the Solv3D job assistant does)."""
    part, out = Path(part).resolve(), Path(out).resolve()
    if out == part and not replace:
        raise CadError("--out must be a new file (or pass --replace when the caller keeps a backup)")
    if not part.is_file():
        raise CadError(f"{part} not found")
    res: dict = {"schema": EDIT_SCHEMA, "part": str(part), "out": str(out), "ops": []}
    with tempfile.TemporaryDirectory(prefix="cad-egd-se-") as tmp, session() as app:
        work = Path(tmp) / part.name
        shutil.copy2(part, work)
        doc = open_doc(app, work)
        try:
            res["before"] = dict(zip(("size_mm", "volume_mm3"), _body(doc), strict=True))
            for op in ops:
                try:
                    res["ops"].append({"op": op, "ok": True, "result": _apply(doc, op)})
                except Exception as exc:  # noqa: BLE001 - report it; the rest still run
                    res["ops"].append({"op": op, "ok": False, "error": str(exc)[:300]})
            res["after"] = dict(zip(("size_mm", "volume_mm3"), _body(doc), strict=True))
            res["dimensions"] = {k: _from_si(k, v.Value) for k, v in _dims(doc).items()}
            fs = doc.DesignEdgebarFeatures
            res["features"] = [fs.Item(i).Name for i in range(1, fs.Count + 1)]
            doc.Save()
        finally:
            try:
                doc.Close(False)
            except Exception:  # noqa: BLE001
                pass
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(work, out)
    res["ok"] = all(o["ok"] for o in res["ops"])
    if stl is not None:
        res["stl"] = export(out, stl)
    return res
