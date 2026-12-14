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
