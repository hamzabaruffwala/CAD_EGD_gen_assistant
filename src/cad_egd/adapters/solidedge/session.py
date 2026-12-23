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


def _busy(fn, tries: int = 40):
    """Call `fn`, waiting while Solid Edge says it is busy ("call was rejected by callee")."""
    for i in range(tries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            if "-2147418111" not in str(exc) and "rejected" not in str(exc).lower() or i == tries - 1:
                raise
            time.sleep(0.5)
    return None


def _same_file(a, b: Path) -> bool:
    try:
        return Path(str(a)).resolve() == b.resolve()
    except (OSError, ValueError):
        return str(a).lower() == str(b).lower()


def _loaded(doc, path: Path) -> bool:
    """Whether an opened document really holds its model. ``Documents.Open`` sometimes hands back a stub: a bare
    object without the document's members (no Models, no RefPlanes), or a part with no model in it yet."""
    ext = path.suffix.lower()
    try:
        if ext in (".par", ".psm"):
            return _busy(lambda: doc.Models.Count) >= 1
        if ext == ".asm":
            return _busy(lambda: doc.Occurrences.Count) >= 1
    except Exception:  # noqa: BLE001 - the stub has no such member, or it isn't answering yet
        return False
    return True


def _find_open(app, path: Path):
    try:
        docs = app.Documents
        n = docs.Count
    except Exception:  # noqa: BLE001 - a fake, or none open
        return None
    for i in range(1, n + 1):
        try:
            d = docs.Item(i)
            if _same_file(d.FullName, path):
                return d
        except Exception:  # noqa: BLE001
            continue
    return None


def open_doc(app, path: Path, tries: int = 4):
    """Open a document and make sure it is the real thing. ``Documents.Open`` can fail on the first call after a
    start, and it can return a stub without the document's members (then ``inspect`` saw no features and edits
    found nothing to work on). So: open, take the document from ``app.Documents`` by its full name once it is
    listed there, check its model is loaded, and otherwise close it and open it again."""
    path = Path(path)
    last: object = None
    for i in range(tries):
        opened = None
        try:
            opened = _busy(lambda: app.Documents.Open(str(path)))
        except Exception as exc:  # noqa: BLE001 - the first Open after a start sometimes fails
            last = exc
        doc = None
        for k in range(8):                           # the real document can take a few seconds to be listed
            doc = _find_open(app, path) or opened
            if doc is not None and _loaded(doc, path):
                return doc
            if doc is None and opened is None:
                break
            time.sleep(0.25 * (k + 1))
        if doc is not None:
            last = "it came back empty (no model in it)"
            try:
                doc.Close(False)
            except Exception:  # noqa: BLE001
                pass
        time.sleep(1.0 * (i + 1))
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
            out: dict = {"part": str(part), "size_mm": _range_mm(doc), "bounds_mm": _bounds(doc), "features": [],
                         "variables": []}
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
# `cad-egd se edit` applies operations (`cad-egd/se-edit@1`) to a copy of a part. It never writes over the
# part: the result goes to --out, and the app replaces the original only after the operator approves. Each op
# is checked (the volume or the body must change the right way); an op that fails is reported and the rest
# still run, so the AI sees exactly what took. The op reference is in .claude/skills/edit-job-file/SKILL.md.
#
# Coordinates are millimetres in the part's own axes. A sketch plane is top (XY: x -> X, y -> Y), right
# (YZ: x -> Y, y -> Z) or front (XZ: x -> X, y -> Z), optionally moved `offset` mm along its normal. Points
# are mapped onto Solid Edge's sketch through the profile's own frame (Convert2DCoordinate), so an offset
# plane that Solid Edge happens to orient the other way still puts the shape where it was asked.

EDIT_SCHEMA = "cad-egd/se-edit@1"
PLANES = {"top": 1, "right": 2, "front": 3}          # RefPlane_1 XY, RefPlane_2 YZ, RefPlane_3 XZ
NORMAL_AXIS = {"top": 2, "right": 0, "front": 1}     # the axis each plane faces along (Z, X, Y)
SHAPE_OPS = {"hole": "cut", "cut_rect": "cut", "cut_slot": "cut", "cut_profile": "cut",
             "pad_circle": "pad", "pad_rect": "pad", "pad_slot": "pad", "pad_profile": "pad"}
OPS = ("set_dimension", *SHAPE_OPS, "revolve_cut", "revolve_pad", "fillet", "chamfer", "mirror", "save_mirrored",
       "delete")
MM = 0.001
TWO_PI = 6.283185307179586
_NORMALS: dict[tuple[str, bool], int] = {}           # which AddParallelByDistance side gives +/- offsets


def pmi(doc):
    """The part's PMI (where a synchronous part keeps its dimensions). Late binding asks for it the wrong way
    ("member not found"), so it is fetched as a plain property-get by its dispatch id. No type-library
    wrappers are generated: once they exist, win32com hands back part-typed objects even for drawings."""
    import pythoncom
    import win32com.client.dynamic
    raw = doc._oleobj_
    return win32com.client.dynamic.Dispatch(raw.Invoke(raw.GetIDsOfNames("PMI"), 0, pythoncom.DISPATCH_PROPERTYGET, True))


def _body(doc) -> tuple[list[float], float]:
    b = doc.Models.Item(1).Body
    lo, hi = _busy(b.GetRange)
    return [round((hi[i] - lo[i]) * 1000, 3) for i in range(3)], round(_busy(lambda: b.Volume) * 1e9, 2)


def _bounds(doc) -> list[list[float]] | None:
    try:
        lo, hi = _busy(doc.Models.Item(1).Body.GetRange)
        return [[round(c * 1000, 3) for c in lo], [round(c * 1000, 3) for c in hi]]
    except Exception:  # noqa: BLE001 - no body yet, or a fake
        return None


def _faces(doc) -> int:
    try:
        return int(_busy(lambda: doc.Models.Item(1).Body.Faces(1).Count))
    except Exception:  # noqa: BLE001
        return -1


def _dims(doc) -> dict:
    """Named dimensions: synchronous parts keep them in PMI; ordered parts in Variables."""
    out = {}
    try:
        ds = (doc.PMI if not hasattr(doc, "_oleobj_") else pmi(doc)).Dimensions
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


# ---- numbers in an op
def _num(op: dict, key: str, default: float | None = None, positive: bool = False) -> float:
    raw = op.get(key, default)
    if raw is None:
        raise CadError(f"{op.get('op')} needs {key}")
    if isinstance(raw, bool):
        raise CadError(f"{key} must be a number, not {raw!r}")
    try:
        v = float(raw)
    except (TypeError, ValueError) as exc:
        raise CadError(f"{key} must be a number, not {raw!r}") from exc
    if positive and v <= 0:
        raise CadError(f"{key} must be more than 0 (is {v:g})")
    return v


def _plane_name(op: dict, key: str = "plane") -> str:
    p = op.get(key)
    if p not in PLANES:
        raise CadError(f"{key} must be one of {', '.join(PLANES)}, not {p!r}")
    return p


# ---- planes, sketches and the frame mapping
def _world(plane: str, offset: float, x: float, y: float) -> tuple[float, float, float]:
    """A sketch point (mm, in the plane's x/y, `offset` mm along its normal) as a model point in metres."""
    p = (x, y, offset) if plane == "top" else (offset, x, y) if plane == "right" else (x, offset, y)
    return p[0] * MM, p[1] * MM, p[2] * MM


def _in_plane(plane: str, p: tuple[float, float, float]) -> tuple[float, float]:
    """The sketch x/y (mm) of a model point given in mm."""
    return (p[0], p[1]) if plane == "top" else (p[1], p[2]) if plane == "right" else (p[0], p[2])


def _frame(prof):
    def at(u: float, v: float) -> list[float]:
        return [float(c) for c in prof.Convert2DCoordinate(u, v)[-3:]]
    o, pu, pv = at(0.0, 0.0), at(0.01, 0.0), at(0.0, 0.01)
    return o, [(pu[i] - o[i]) / 0.01 for i in range(3)], [(pv[i] - o[i]) / 0.01 for i in range(3)]


def _to_uv(fr, p) -> tuple[float, float]:
    o, u, v = fr
    d = [p[i] - o[i] for i in range(3)]
    return sum(d[i] * u[i] for i in range(3)), sum(d[i] * v[i] for i in range(3))


def _drop(x) -> None:
    try:
        if x is not None:
            x.Delete()
    except Exception:  # noqa: BLE001
        pass


def _ref_plane(doc, name: str, offset: float = 0.0):
    """The named reference plane, or a plane parallel to it `offset` mm along its normal (checked: Solid Edge's
    "normal side" flag decides which way it goes, and that is learnt once per direction)."""
    base = doc.RefPlanes.Item(PLANES[name])
    if abs(offset) < 1e-9:
        return base
    ax, key = NORMAL_AXIS[name], (name, offset > 0)
    order = [_NORMALS[key]] if key in _NORMALS else []
    order += [n for n in (1, 2) if n not in order]
    for normal in order:
        try:
            pl = _busy(lambda n=normal: doc.RefPlanes.AddParallelByDistance(base, abs(offset) * MM, n))
        except Exception:  # noqa: BLE001
            continue
        at = _plane_at(doc, pl, ax)
        if abs(at - offset) < 1e-3:
            _NORMALS[key] = normal
            return pl
        _drop(pl)
    raise CadError(f"Solid Edge wouldn't make a plane {offset:g} mm from the {name} plane")


def _flat(v) -> list[float]:
    out: list[float] = []
    for x in v if isinstance(v, (list, tuple)) else [v]:
        out += _flat(x) if isinstance(x, (list, tuple)) else [float(x)]
    return out


def _plane_at(doc, pl, ax: int) -> float:
    """Where a plane sits along an axis (mm): from its root point, else from a sketch's frame (that sketch is
    left in place: deleting it can take the plane with it)."""
    try:
        return _flat(pl.GetRootPoint())[-3:][ax] * 1000
    except Exception:  # noqa: BLE001
        return _frame(doc.ProfileSets.Add().Profiles.Add(pl))[0][ax] * 1000


def _sketch(doc, plane_obj, name: str, offset: float):
    """A new profile on `plane_obj` and a function from sketch mm (the named plane's x/y) to its own u/v."""
    prof = doc.ProfileSets.Add().Profiles.Add(plane_obj)
    fr = _frame(prof)
    return prof, (lambda x, y: _to_uv(fr, _world(name, offset, x, y)))


def _ends(el, kind: str):
    """(keypoint index, (u, v)) of an element's two ends."""
    s, e = el.GetStartPoint(), el.GetEndPoint()
    s, e = (float(s[-2]), float(s[-1])), (float(e[-2]), float(e[-1]))
    return [(0, s), (1, e)] if kind == "line" else [(1, s), (2, e)]


def _draw(prof, segs, to_uv, axis=None):
    """Draw closed outline segments (mm) on the profile, tie their ends together and close it. With `axis`
    ((x1, y1), (x2, y2)) one line is made the axis of revolution (an outline edge on it, or a new line);
    returns that axis."""
    els = []
    for s in segs:
        if s[0] == "circle":
            c = to_uv(*s[1])
            prof.Circles2d.AddByCenterRadius(c[0], c[1], s[2] * MM)
            continue
        pts = [to_uv(*p) for p in s[1:]]
        if s[0] == "line":
            els.append(("line", prof.Lines2d.AddBy2Points(*pts[0], *pts[1]), s))
        else:
            els.append(("arc", prof.Arcs2d.AddByStartAlongEnd(*pts[0], *pts[1], *pts[2]), s))
    rel = prof.Relations2d
    for i in range(len(els)):
        (k1, e1, _), (k2, e2, _) = els[i], els[(i + 1) % len(els)]
        if len(els) < 2:
            break
        try:
            best = min(((a, b) for a in _ends(e1, k1) for b in _ends(e2, k2)),
                       key=lambda ab: (ab[0][1][0] - ab[1][1][0]) ** 2 + (ab[0][1][1] - ab[1][1][1]) ** 2)
            rel.AddKeypoint(e1, best[0][0], e2, best[1][0])
        except Exception:  # noqa: BLE001 - the ends already meet; the relation only keeps them together
            pass
    ref = None
    if axis is not None:
        (ax1, ay1), (ax2, ay2) = axis
        line = None
        for kind, el, s in els:                      # an outline edge lying on the axis is the axis itself
            if kind == "line" and all(_off_line(p, axis) < 1e-6 for p in s[1:]):
                line = el
                break
        if line is None:
            a, b = to_uv(ax1, ay1), to_uv(ax2, ay2)
            line = prof.Lines2d.AddBy2Points(*a, *b)
        ref = prof.SetAxisOfRevolution(line)
    if prof.End(0) != 0:
        raise CadError("Solid Edge didn't accept the sketch (check the outline closes and doesn't cross itself)")
    return ref


def _off_line(p, axis) -> float:
    (x1, y1), (x2, y2) = axis
    ln = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
    return abs((x2 - x1) * (y1 - p[1]) - (x1 - p[0]) * (y2 - y1)) / ln if ln else float("inf")


def _last_feature(doc) -> str:
    fs = doc.DesignEdgebarFeatures
    names = [fs.Item(i).Name for i in range(1, fs.Count + 1)]
    return next((n for n in reversed(names) if not n.startswith("RefPlane")), "?")


def _name(doc, f) -> str:
    try:
        return str(f.Name)
    except Exception:  # noqa: BLE001
        return _last_feature(doc)


def _undo(doc, f) -> None:
    _drop(f)


# ---- shapes: outlines for each shape op, copies for a pattern
def _segments(op: dict):
    from ...core import outline as O
    kind = op["op"]
    try:
        if kind in ("hole", "pad_circle"):
            return O.circle(_num(op, "x"), _num(op, "y"), _num(op, "diameter", positive=True)), (op["x"], op["y"])
        if kind in ("cut_rect", "pad_rect"):
            return O.rect(_num(op, "x"), _num(op, "y"), _num(op, "width", positive=True), _num(op, "height", positive=True),
                          _num(op, "angle", 0)), (op["x"], op["y"])
        if kind in ("cut_slot", "pad_slot"):
            return O.slot(_num(op, "x"), _num(op, "y"), _num(op, "length", positive=True), _num(op, "width", positive=True),
                          _num(op, "angle", 0)), (op["x"], op["y"])
        segs = O.parse_path(op.get("path"))
    except O.OutlineError as exc:
        raise CadError(str(exc)) from exc
    (x0, y0), (x1, y1) = O.bbox(segs)
    return segs, ((x0 + x1) / 2, (y0 + y1) / 2)


def _copies(op: dict):
    """The shape op's outline for each copy of its pattern: [(segments, centre)], the shape itself first."""
    from ...core import outline as O
    segs, anchor = _segments(op)
    anchor = (float(anchor[0]), float(anchor[1]))
    try:
        moves = O.pattern_moves(op.get("pattern"), anchor)
        axes = O.mirror_axes(op.get("mirror"))
    except O.OutlineError as exc:
        raise CadError(str(exc)) from exc
    out = [(O.transform(segs, dx, dy, rot, about), (anchor[0] + dx, anchor[1] + dy)) for dx, dy, rot, about in moves]
    for ax in axes:                                  # mirror-image copies across the sketch's x = 0 / y = 0 lines
        for sg, (cx, cy) in list(out):
            m = O.reflect(sg, ax)
            if not any(O.same_outline(m, o) for o, _ in out):    # a shape on the line is its own mirror image
                out.append((m, (-cx, cy) if ax == "x" else (cx, -cy)))
    return out


# ---- cuts and pads
def _try_cut(doc, coll, plane_obj, name: str, offset: float, segs, side: int, depth: float | None):
    """One cut or pad; returns (feature or None, volume change). A call that raises may still have cut."""
    before = _body(doc)[1]
    prof, to_uv = _sketch(doc, plane_obj, name, offset)
    _draw(prof, segs, to_uv)
    f = None
    try:
        f = coll.AddThroughAll(prof, 1, side) if depth is None else coll.AddFinite(prof, 1, side, depth)
    except Exception:  # noqa: BLE001 - the volume decides
        pass
    return f, _body(doc)[1] - before


def _through(doc, coll, name: str, segs) -> str:
    """A cut through everything. Solid Edge's through-all goes one way from its sketch plane, and a part can
    sit on both sides of that plane; so the sketch goes on a plane just outside each end of the part, each
    direction is tried and the cut that removes the most is kept."""
    lo, hi = _busy(doc.Models.Item(1).Body.GetRange)
    ax = NORMAL_AXIS[name]
    tries, planes = [], []
    for off in (lo[ax] * 1000 - 1.0, hi[ax] * 1000 + 1.0):
        try:
            pl = _ref_plane(doc, name, off)
        except CadError:
            continue
        planes.append(pl)
        for side in (1, 2):
            f, dv = _try_cut(doc, coll, pl, name, off, segs, side, None)
            _undo(doc, f)
            if dv < -1e-3:
                tries.append((-dv, len(planes) - 1, off, side))
    if not tries:
        for pl in planes:
            _drop(pl)
        raise CadError("it didn't remove any material: check x, y and the plane")
    removed, k, off, side = max(tries)
    f, dv = _try_cut(doc, coll, planes[k], name, off, segs, side, None)
    for i, pl in enumerate(planes):
        if i != k:
            _drop(pl)
    if dv > -1e-3:
        raise CadError("Solid Edge didn't make the cut again after trying it")
    return f"{_name(doc, f)} through everything ({-dv:.1f} mm³ removed)"


def _extrude_one(doc, op: dict, segs) -> str:
    """Cut or pad one outline. A through cut goes through the whole part (see _through). A blind cut or pad
    starts on the sketch plane; each side is tried (or both at once with symmetric) and the first that changes
    the volume the right way is kept."""
    cut = SHAPE_OPS[op["op"]] == "cut"
    model = doc.Models.Item(1)
    name = _plane_name(op)
    depth = op.get("depth")
    if cut and depth in (None, "through", "thru"):
        return _through(doc, model.ExtrudedCutouts, name, segs)
    if depth in (None, "through", "thru"):
        raise CadError("a pad needs depth (mm)")
    depth = _num(op, "depth", positive=True)
    offset = _num(op, "offset", 0)
    coll = model.ExtrudedCutouts if cut else model.ExtrudedProtrusions
    plane = _ref_plane(doc, name, offset)
    sides = [3] if op.get("symmetric") else {"front": [2], "back": [1]}.get(op.get("side", ""), [2, 1])
    for side in sides:
        f, dv = _try_cut(doc, coll, plane, name, offset, segs, side, depth * MM)
        if (dv < -1e-3) if cut else (dv > 1e-3):
            return f"{_name(doc, f)} ({abs(dv):.1f} mm³ {'removed' if cut else 'added'})"
        _undo(doc, f)
    raise CadError("it didn't " + ("remove" if cut else "add") + " any material on either side of the plane: check x, y, "
                   "the plane, offset and side")


def _extrude(doc, op: dict) -> str:
    """A shape op: each copy of its pattern is its own feature; a hole's countersink or counterbore follows."""
    made, failed = [], []
    copies = _copies(op)
    for segs, (cx, cy) in copies:
        try:
            msg = _extrude_one(doc, op, segs)
            if op["op"] == "hole":
                if op.get("countersink") and op.get("counterbore"):
                    raise CadError("a hole has a countersink or a counterbore, not both")
                if op.get("countersink"):
                    msg += "; " + _countersink(doc, op, cx, cy)
                if op.get("counterbore"):
                    msg += "; " + _counterbore(doc, op, cx, cy)
            made.append(msg)
        except Exception as exc:  # noqa: BLE001
            failed.append(f"at ({cx:g}, {cy:g}): {str(exc)[:200]}")
    if failed:
        raise CadError(f"{len(made)} of {len(copies)} made" + (f" ({'; '.join(made)})" if made else "")
                       + "; failed " + "; ".join(failed))
    return made[0] if len(made) == 1 else f"{len(made)} copies: " + "; ".join(made)


# ---- hole heads
def _face(doc, op: dict, sub: dict) -> tuple[float, int]:
    """Where a hole's head starts along the plane's normal (mm) and which way the material lies (+1/-1)."""
    lo, hi = _busy(doc.Models.Item(1).Body.GetRange)
    ax = NORMAL_AXIS[op["plane"]]
    face, inward = sub.get("face", "max"), sub.get("inward")
    if inward not in (None, 1, -1):
        raise CadError("inward is 1 or -1 (the direction along the plane's normal that goes into the material)")
    if face == "max":
        return hi[ax] * 1000, inward or -1
    if face == "min":
        return lo[ax] * 1000, inward or 1
    try:
        at = float(face)
    except (TypeError, ValueError) as exc:
        raise CadError("face is max, min or a position in mm along the plane's normal") from exc
    if inward is None:
        raise CadError("with a face position in mm, say inward: 1 or -1 (which way the material lies)")
    return at, inward


_CONTAINING = {"top": ("right", 0), "right": ("front", 0), "front": ("right", 0)}   # a plane through the hole axis


def _countersink(doc, op: dict, cx: float, cy: float) -> str:
    """A cone revolved about the hole's axis (Solid Edge's own countersink hole fails on these parts)."""
    import math
    cs = op["countersink"]
    if not isinstance(cs, dict):
        raise CadError("countersink is {diameter, angle, face, inward}")
    d, cd = _num(op, "diameter", positive=True), _num(cs, "diameter", positive=True)
    ang = _num(cs, "angle", 90)
    if cd <= d:
        raise CadError("the countersink diameter must be larger than the hole")
    if not 30 <= ang <= 150:
        raise CadError(f"countersink angle {ang:g} is outside 30..150 degrees")
    face, inward = _face(doc, op, cs)
    big_r = cd / 2
    h = big_r / math.tan(math.radians(ang / 2))
    plane = op["plane"]
    ax = NORMAL_AXIS[plane]
    a3 = list(_world(plane, face, cx, cy))
    a3 = [c * 1000 for c in a3]
    c3 = list(a3)
    c3[ax] += inward * h
    radial = 1 if plane == "top" else 2                 # Y for a Z axis; Z for an X or Y axis
    b3 = list(a3)
    b3[radial] += big_r
    cont = _CONTAINING[plane][0]
    off = a3[0] if cont == "right" else a3[1]           # the containing plane passes through the axis
    a, b, c = _in_plane(cont, a3), _in_plane(cont, b3), _in_plane(cont, c3)
    segs = [("line", a, b), ("line", b, c), ("line", c, a)]
    model = doc.Models.Item(1)
    pl = _ref_plane(doc, cont, off)
    r = d / 2
    hh = (big_r - r) / math.tan(math.radians(ang / 2))
    expect = math.pi * hh * (big_r ** 2 + big_r * r + r * r) / 3 - math.pi * r * r * hh
    best = None
    for side in (2, 1):
        before = _body(doc)[1]
        prof, to_uv = _sketch(doc, pl, cont, off)
        axis = _draw(prof, segs, to_uv, axis=(c, a))
        f = None
        for fn in ("AddFiniteSync", "AddFinite"):
            try:
                f = getattr(model.RevolvedCutouts, fn)(prof, axis, 1, side, TWO_PI)
                break
            except Exception:  # noqa: BLE001
                continue
        dv = _body(doc)[1] - before
        if dv < -1e-3:
            best = (f, -dv)
            break
        _undo(doc, f)
    if best is None:
        raise CadError("the countersink removed no material: check face and inward")
    f, removed = best
    if abs(removed - expect) > max(0.35 * expect, 0.5):
        warn = f" (expected about {expect:.1f} mm³: check the face is where the head sits)"
    else:
        warn = ""
    return f"countersink Ø{cd:g}×{ang:g}° {_name(doc, f)} ({removed:.1f} mm³){warn}"


def _counterbore(doc, op: dict, cx: float, cy: float) -> str:
    import math
    cb = op["counterbore"]
    if not isinstance(cb, dict):
        raise CadError("counterbore is {diameter, depth, face, inward}")
    d, bd, depth = _num(op, "diameter", positive=True), _num(cb, "diameter", positive=True), _num(cb, "depth", positive=True)
    if bd <= d:
        raise CadError("the counterbore diameter must be larger than the hole")
    face, inward = _face(doc, op, cb)
    plane = op["plane"]
    model = doc.Models.Item(1)
    pl = _ref_plane(doc, plane, face)
    segs = [("circle", (cx, cy), bd / 2)]
    expect = math.pi * (bd * bd - d * d) / 4 * depth
    results = []
    for side in (1, 2):
        f, dv = _try_cut(doc, model.ExtrudedCutouts, pl, plane, face, segs, side, depth * MM)
        _undo(doc, f)
        if dv < -1e-3:
            results.append((abs(-dv - expect), side, -dv))
    if not results:
        raise CadError("the counterbore removed no material: check face and inward")
    _, side, _ = min(results)
    f, dv = _try_cut(doc, model.ExtrudedCutouts, pl, plane, face, segs, side, depth * MM)
    if dv > -1e-3:
        raise CadError("Solid Edge didn't make the counterbore again after trying it")
    return f"counterbore Ø{bd:g}×{depth:g} {_name(doc, f)} ({-dv:.1f} mm³)"


# ---- revolve
def _revolve(doc, op: dict) -> str:
    from ...core import outline as O
    cut = op["op"] == "revolve_cut"
    name = _plane_name(op)
    offset = _num(op, "offset", 0)
    try:
        segs = O.parse_path(op.get("path"))
        axis = op.get("axis")
        if not isinstance(axis, list) or len(axis) != 2:
            raise CadError("axis is [[x1, y1], [x2, y2]]: two points on the axis, in the sketch plane")
        a1, a2 = O._pt(axis[0], "axis[0]"), O._pt(axis[1], "axis[1]")
    except O.OutlineError as exc:
        raise CadError(str(exc)) from exc
    if (a1[0] - a2[0]) ** 2 + (a1[1] - a2[1]) ** 2 < 1e-12:
        raise CadError("the axis needs two different points")
    angle = _num(op, "angle", 360)
    if not 0 < angle <= 360:
        raise CadError("angle is in degrees, more than 0 and up to 360")
    model = doc.Models.Item(1)
    coll = model.RevolvedCutouts if cut else model.RevolvedProtrusions
    plane = _ref_plane(doc, name, offset)
    for side in (2, 1):
        before = _body(doc)[1]
        prof, to_uv = _sketch(doc, plane, name, offset)
        ref = _draw(prof, segs, to_uv, axis=(a1, a2))
        f = None
        for fn in ("AddFiniteSync", "AddFinite"):
            try:
                f = getattr(coll, fn)(prof, ref, 1, side, angle / 360 * TWO_PI)
                break
            except Exception:  # noqa: BLE001
                continue
        dv = _body(doc)[1] - before
        if (dv < -1e-3) if cut else (dv > 1e-3):
            return f"{_name(doc, f)} ({abs(dv):.1f} mm³ {'removed' if cut else 'added'})"
        _undo(doc, f)
    raise CadError("the revolve " + ("removed" if cut else "added") + " no material: check the outline sits on one side "
                   "of the axis and touches the part")


# ---- fillets and chamfers
def _edges(doc, sel) -> list:
    from ...core import outline as O
    body = doc.Models.Item(1).Body
    es = _busy(lambda: body.Edges(1))                  # igQueryAll
    objs, boxes, kinds = [], [], []
    for i in range(1, es.Count + 1):
        e = es.Item(i)
        lo, hi = e.GetRange()
        objs.append(e)
        boxes.append((tuple(c * 1000 for c in lo), tuple(c * 1000 for c in hi)))
        kinds.append(_edge_kind(e))
    blo, bhi = _busy(body.GetRange)
    try:
        idx = O.select_edges(boxes, sel, (tuple(c * 1000 for c in blo), tuple(c * 1000 for c in bhi)),
                             kinds if all(k for k in kinds) else None)
    except O.OutlineError as exc:
        raise CadError(str(exc)) from exc
    if not idx:
        raise CadError(f"no edges match {sel!r} (the part spans {_bounds(doc)} mm)")
    return [objs[i] for i in idx]


def _edge_kind(e) -> str | None:
    """line or curve: an edge is straight when its length equals the distance between its ends."""
    try:
        t0, t1 = _flat(e.GetParamExtents())[-2:]
        length = _flat(e.GetLengthAtParam(t0, t1))[-1]
        ends = _flat(e.GetEndPoints())[-6:]
        gap = sum((ends[i] - ends[i + 3]) ** 2 for i in range(3)) ** 0.5
        return "line" if abs(length - gap) < 1e-7 and gap > 1e-9 else "curve"
    except Exception:  # noqa: BLE001
        return None


def _round(doc, op: dict) -> str:
    fillet = op["op"] == "fillet"
    size = _num(op, "radius" if fillet else "distance", positive=True)
    edges = _edges(doc, op.get("edges", "all"))
    model = doc.Models.Item(1)
    before = _body(doc)[1]
    f = None
    try:
        if fillet:
            f = model.Rounds.Add(len(edges), tuple(edges), (size * MM,) * len(edges), False, False, False, False)
        else:
            f = model.Chamfers.AddEqualSetback(len(edges), tuple(edges), size * MM)
    except Exception as exc:  # noqa: BLE001
        err = exc
    else:
        err = None
    dv = _body(doc)[1] - before
    if abs(dv) < 1e-4:
        _undo(doc, f)
        raise CadError(f"Solid Edge made no {'round' if fillet else 'chamfer'} on those {len(edges)} edges"
                       + (f" ({str(err)[:120]})" if err else "") + ": the size may be too big for the faces beside them")
    what = f"R{size:g}" if fillet else f"{size:g} mm"
    return f"{_name(doc, f)}: {what} on {len(edges)} edge{'s' if len(edges) != 1 else ''} ({dv:+.1f} mm³)"


# ---- mirror
def _snapshot(doc):
    try:
        doc.Models.Item(1).Recompute()
    except Exception:  # noqa: BLE001
        pass
    return _bounds(doc), _faces(doc), _body(doc)[1]


def _feature_count(doc) -> int:
    try:
        return int(doc.DesignEdgebarFeatures.Count)
    except Exception:  # noqa: BLE001
        return -1


def _ready(doc, seconds: float = 30.0) -> None:
    """Wait until Solid Edge answers again (it is busy for a while after writing a file)."""
    end = time.time() + seconds
    while time.time() < end:
        try:
            doc.Models.Item(1).Body.GetRange()
            return
        except Exception:  # noqa: BLE001
            time.sleep(0.5)


def _mirror(doc, op: dict) -> str:
    name = _plane_name(op)
    offset = _num(op, "offset", 0)
    keep = op.get("keep_original", True)
    if not isinstance(keep, bool):
        raise CadError("keep_original is true (add the mirror image: a symmetric part) or false (flip the part)")
    model = doc.Models.Item(1)
    plane = _ref_plane(doc, name, offset)
    before, n0 = _snapshot(doc), _feature_count(doc)
    f = _busy(lambda: model.MirrorParts.Add(plane) if keep else model.MirrorParts.AddByBodies(plane, 1, (model.Body,), True))
    after, n1 = _snapshot(doc), _feature_count(doc)
    if n1 <= n0 and f is None:
        raise CadError("Solid Edge made no mirror feature")
    if after[:2] == before[:2] and abs(after[2] - before[2]) < 1e-3:
        return f"{_name(doc, f)}: no visible change (the part is already symmetric about that plane)"
    how = "mirror image added" if keep else "flipped"
    msg = f"{_name(doc, f)}: {how} about the {name} plane{f' at {offset:g} mm' if offset else ''}; now spans {after[0]} mm"
    ax = NORMAL_AXIS[name]
    if keep and before[0] and before[0][0][ax] < offset - 0.01 and before[0][1][ax] > offset + 0.01:
        msg += ("; note: the part crossed the plane, so a hole or cut on one side only is now filled by the mirrored "
                "material (for symmetric cuts use the cut's own mirror key instead)")
    return msg


def _save_mirrored(doc, op: dict, ctx: dict) -> str:
    name = _plane_name(op)
    fname = str(op.get("file") or "")
    if not fname or Path(fname).name != fname or not fname.lower().endswith(".par"):
        raise CadError("file is a plain file name ending in .par; it is written next to --out")
    dst = ctx["out_dir"] / fname
    if dst.exists() and not op.get("overwrite"):
        raise CadError(f"{fname} already exists next to the output; pick another name (or overwrite: true)")
    plane = _ref_plane(doc, name, _num(op, "offset", 0))
    tmp = ctx["tmp"] / fname
    _busy(lambda: doc.Models.SaveAsMirrorPart(str(tmp), plane, False, 0, ()))
    for _ in range(40):
        if tmp.is_file():
            break
        time.sleep(0.25)
    _ready(doc)
    if not tmp.is_file():
        raise CadError("Solid Edge wrote no mirrored part")
    ctx["pending"].append((tmp, dst))
    return f"wrote {fname}: the opposite-hand part (mirrored about the {name} plane)"


# ---- dispatch
_ADDS_FEATURE = (*SHAPE_OPS, "revolve_cut", "revolve_pad", "fillet", "chamfer", "mirror")


def _body_mirror(doc) -> str | None:
    """The name of a body mirror already in the part, if any."""
    try:
        mp = doc.Models.Item(1).MirrorParts
        return str(mp.Item(1).Name) if mp.Count else None
    except Exception:  # noqa: BLE001 - none, or a fake
        return None


def _apply(doc, op: dict, ctx: dict | None = None) -> str:
    kind = op.get("op")
    ctx = ctx if ctx is not None else {}
    if kind in _ADDS_FEATURE:
        mirror = ctx.get("mirrored") or _body_mirror(doc)
        if mirror:
            raise CadError(f"the part has a body mirror ({mirror}) and Solid Edge adds no features after one: put mirror last, "
                           "after every cut, pad, revolve, fillet and chamfer. A part that was already mirrored needs the "
                           "change made in Solid Edge by hand (or edit the part before it was mirrored)")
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
    if kind in SHAPE_OPS:
        return _extrude(doc, op)
    if kind in ("revolve_cut", "revolve_pad"):
        return _revolve(doc, op)
    if kind in ("fillet", "chamfer"):
        return _round(doc, op)
    if kind == "mirror":
        msg = _mirror(doc, op)
        ctx["mirrored"] = msg.split(":")[0]
        return msg
    if kind == "save_mirrored":
        if "out_dir" not in ctx:
            raise CadError("save_mirrored only works inside an edit run")
        return _save_mirrored(doc, op, ctx)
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
    the part itself only with `replace` (the caller keeps the backup; the Solv3D job assistant does).
    Opposite-hand parts made by ``save_mirrored`` are written next to `out` and listed under ``files``."""
    part, out = Path(part).resolve(), Path(out).resolve()
    if out == part and not replace:
        raise CadError("--out must be a new file (or pass --replace when the caller keeps a backup)")
    if not part.is_file():
        raise CadError(f"{part} not found")
    res: dict = {"schema": EDIT_SCHEMA, "part": str(part), "out": str(out), "ops": [], "files": []}
    with tempfile.TemporaryDirectory(prefix="cad-egd-se-") as tmp, session() as app:
        work = Path(tmp) / part.name
        shutil.copy2(part, work)
        side = Path(tmp) / "mirrored"
        side.mkdir()
        ctx = {"tmp": side, "out_dir": out.parent, "pending": []}
        doc = open_doc(app, work)
        try:
            res["before"] = dict(zip(("size_mm", "volume_mm3"), _body(doc), strict=True))
            res["before"]["bounds_mm"] = _bounds(doc)
            for op in ops:
                try:
                    if not isinstance(op, dict):
                        raise CadError("each op is an object like {\"op\": \"hole\", ...}")
                    res["ops"].append({"op": op, "ok": True, "result": _apply(doc, op, ctx)})
                except Exception as exc:  # noqa: BLE001 - report it; the rest still run
                    res["ops"].append({"op": op, "ok": False, "error": str(exc)[:400]})
            res["after"] = dict(zip(("size_mm", "volume_mm3"), _body(doc), strict=True))
            if ctx.get("mirrored"):           # Body.Volume isn't refreshed after a body mirror
                try:
                    vol = _flat(doc.Models.Item(1).Body.ComputePhysicalProperties(1.0, 0.99))[0]
                    res["after"]["volume_mm3"] = round(vol * 1e9, 2)
                except Exception:  # noqa: BLE001
                    pass
            res["after"]["bounds_mm"] = _bounds(doc)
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
        for src, dst in ctx["pending"]:
            shutil.copy2(src, dst)
            res["files"].append(str(dst))
    res["ok"] = all(o["ok"] for o in res["ops"])
    if stl is not None:
        res["stl"] = export(out, stl)
    return res
