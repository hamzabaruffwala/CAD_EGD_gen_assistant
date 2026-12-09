"""Part spec -> solid -> STEP + STL + FCStd (FreeCAD), and re-measuring a solid against its spec.

``build`` resolves the spec to a numeric plan and hands it to the FreeCAD worker. ``check`` measures a STEP
(or FCStd) file and compares it with what the spec says: overall size, and every plain hole's position and
diameter. The comparison itself (``compare``) is plain Python so it is tested without FreeCAD.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..adapters.freecad import runtime
from ..core.partspec import PartSpec

DEFAULT_TOL = 0.05  # mm; the solid is built from the same numbers, so anything bigger is a real mismatch


def stem_for(spec: PartSpec) -> str:
    base = spec.part_number or spec.name
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-").lower()
    return s or "part"


def build(spec: PartSpec, out_dir: str | Path, stem: str | None = None, python: str | Path | None = None) -> dict[str, Any]:
    """Build the spec's solid and write ``<stem>.step``, ``.stl`` and ``.FCStd`` into ``out_dir``."""
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    props = {"title": spec.name, "material_text": spec.material, "doc_number": spec.part_number or spec.job}
    reply = runtime.run("build", {"plan": spec.plan(), "out_dir": str(out), "stem": stem or stem_for(spec), "props": props},
                        python=python)
    reply["files"] = {k: str(Path(v)) for k, v in reply["files"].items()}
    return reply


def measure(path: str | Path, python: str | Path | None = None) -> dict[str, Any]:
    return runtime.run("measure", {"path": str(Path(path).resolve())}, python=python)["measure"]


@dataclass
class CheckItem:
    what: str
    expected: str
    measured: str
    ok: bool

    def as_dict(self) -> dict[str, Any]:
        return {"what": self.what, "expected": self.expected, "measured": self.measured, "ok": self.ok}


@dataclass
class CheckResult:
    items: list[CheckItem] = field(default_factory=list)
    measure: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(i.ok for i in self.items)

    def as_dict(self) -> dict[str, Any]:
        m = self.measure
        return {"passed": self.passed, "items": [i.as_dict() for i in self.items],
                "measured": {"bbox_mm": m.get("bbox"), "volume_mm3": m.get("volume"), "area_mm2": m.get("area"),
                             "solids": m.get("solids"), "valid": m.get("valid")}}


def compare(spec: PartSpec, m: dict[str, Any], tol: float = DEFAULT_TOL) -> CheckResult:
    """Compare a measurement (from the worker's ``measure`` op) with the spec."""
    res = CheckResult(measure=m)
    res.items.append(CheckItem("single valid solid", "1 solid, valid", f"{m.get('solids')} solid(s), valid={m.get('valid')}",
                               m.get("solids") == 1 and bool(m.get("valid"))))
    (elo, ehi) = spec.expected_bbox()
    (mlo, mhi) = m["bbox"]
    for i, axis in enumerate("XYZ"):
        es, ms = ehi[i] - elo[i], mhi[i] - mlo[i]
        res.items.append(CheckItem(f"overall size {axis}", f"{es:.2f}", f"{ms:.2f}", abs(es - ms) <= tol))
    # a part re-imported from STEP keeps its coordinates; compare holes relative to the bbox centres
    off = [((mlo[i] + mhi[i]) - (elo[i] + ehi[i])) / 2 for i in range(3)]
    cyls = [c for c in m.get("cylinders", []) if c.get("vertical")]
    for h in spec.expected_holes():
        x, y = h["x"] + off[0], h["y"] + off[1]
        want_r = h["diameter"] / 2
        best = min(cyls, key=lambda c: math.hypot(c["x"] - x, c["y"] - y) + abs(c["radius"] - want_r), default=None)
        label = f"{h['feature']} hole Ø{h['diameter']:g} at ({h['x']:g}, {h['y']:g})"
        if best is None:
            res.items.append(CheckItem(label, f"Ø{h['diameter']:g}", "no vertical cylindrical face", False))
            continue
        dpos = math.hypot(best["x"] - x, best["y"] - y)
        dd = abs(best["radius"] - want_r) * 2
        ok = dpos <= tol and dd <= tol
        measured = f"Ø{best['radius'] * 2:.3f} at ({best['x'] - off[0]:.3f}, {best['y'] - off[1]:.3f})"
        if ok and not h["thru"] and h["depth"] is not None:
            depth = best["zmax"] - best["zmin"]
            # the counterbore/countersink/lead-in shortens the plain bore, so only "not deeper than asked" is checked
            ok = depth <= h["depth"] + tol
            measured += f", bore length {depth:.2f}"
        res.items.append(CheckItem(label, f"Ø{h['diameter']:g}", measured, ok))
    return res


def check(spec: PartSpec, solid_path: str | Path, tol: float = DEFAULT_TOL, python: str | Path | None = None) -> CheckResult:
    return compare(spec, measure(solid_path, python=python), tol)
