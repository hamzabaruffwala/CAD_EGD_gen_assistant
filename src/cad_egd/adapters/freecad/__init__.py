"""FreeCAD adapter: reads STEP and FreeCAD (``.FCStd``) files through FreeCAD's own Python, with no window.

FreeCAD is the engine for quick print parts (``cad-egd part ...``). The adapter follows the same
``CadAdapter`` interface as Solid Edge so the BOM and inspection commands work on STEP/FCStd models too:

* ``read_assembly`` - each solid in a STEP file (or each top-level part object in an FCStd) becomes an
  occurrence with its bounding box, converted to metres like every other adapter.
* ``read_part_props`` / ``write_part_props`` - kept in the FCStd document's ``Meta`` map (keys prefixed
  ``cad_egd_``); the title also renames the part object. STEP files carry no editable properties.

All work runs in a subprocess (see ``runtime.py``); set ``CAD_EGD_FREECAD_PYTHON`` if FreeCAD is not found.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.adapter import CadAdapter, CadError
from ...core.model import Assembly, BBox, Occurrence, PartProps, Vec3
from . import runtime

_FIELDS = ("title", "doc_number", "material_text", "cad_material")


def _mm_box_to_m(raw: list[list[float]]) -> BBox:
    (a, b) = raw
    return BBox(Vec3(*(v / 1000.0 for v in a)), Vec3(*(v / 1000.0 for v in b)))


class FreeCADAdapter(CadAdapter):
    name = "freecad"

    def __init__(self, models: str | Path | None = None, python: str | Path | None = None):
        self.root = Path(models) if models else None
        self.python = runtime.require_python(python)

    def _path(self, path: str | Path) -> Path:
        p = Path(path)
        if not p.is_absolute() and self.root is not None:
            p = self.root / p
        if not p.exists():
            raise CadError(f"file not found: {p}")
        return p.resolve()

    def run(self, op: str, request: dict[str, Any]) -> dict[str, Any]:
        return runtime.run(op, request, python=self.python)

    def read_assembly(self, path: str | Path) -> Assembly:
        p = self._path(path)
        shapes = self.run("read_shapes", {"path": str(p)})["shapes"]
        return Assembly(file=str(path), occurrences=[
            Occurrence(name=s["name"], file=f"{p.name}#{s['name']}" if len(shapes) > 1 else p.name, bbox=_mm_box_to_m(s["bbox"]))
            for s in shapes
        ])

    def measure(self, path: str | Path) -> dict[str, Any]:
        """Bounding box (mm), volume, area, and cylindrical/conical faces of a STEP, FCStd or STL file."""
        return self.run("measure", {"path": str(self._path(path))})["measure"]

    def read_part_props(self, path: str | Path) -> PartProps:
        p = self._path(path)
        if p.suffix.lower() != ".fcstd":
            return PartProps(title=p.stem)
        raw = self.run("read_props", {"path": str(p)})["props"]
        return PartProps(**{k: str(raw.get(k, "")) for k in _FIELDS}, cots=raw.get("cots", "") == "True",
                         custom={k: v for k, v in raw.items() if k not in _FIELDS and k != "cots"})

    def write_part_props(self, path: str | Path, props: PartProps, dry_run: bool = False) -> dict[str, tuple[str, str]]:
        p = self._path(path)
        if p.suffix.lower() != ".fcstd":
            raise CadError(f"{p.name}: only FreeCAD (.FCStd) files hold editable properties")
        old = self.read_part_props(p)
        changes = {k: (getattr(old, k), getattr(props, k)) for k in _FIELDS
                   if getattr(props, k) and getattr(old, k) != getattr(props, k)}
        if changes and not dry_run:
            self.run("write_props", {"path": str(p), "props": {k: new for k, (_, new) in changes.items()}})
        return changes


__all__ = ["FreeCADAdapter", "runtime"]
