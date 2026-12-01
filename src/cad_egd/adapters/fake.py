"""An in-memory / YAML-backed adapter for tests, CI and trying the tool without a CAD licence.

A "fake model" is a folder of small YAML files:

* ``<name>.asm.yaml`` - an assembly::

    occurrences:
      - file: Bar.par
        bbox: [[0, 0, 0], [2.3, 0.03, 0.03]]   # metres, assembly coordinates
      - file: Bar_mir.par
        bbox: [[0, 0.62, 0], [2.3, 0.65, 0.03]]
      - file: Frame.asm
        reference_only: true                     # drawn as context, not in the BOM

* ``<part file>.yaml`` - part properties, e.g. ``Bar.par.yaml``::

    title: Side rail
    material_text: 6061 Aluminium SHS 30 x 30

Paths in the API are the "real" file names (``Bar.par``); the adapter maps them to the YAML files.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from ..core.adapter import CadAdapter, CadError
from ..core.model import Assembly, BBox, Occurrence, PartProps, Vec3

_FIELDS = ("title", "doc_number", "material_text", "cad_material")


def _bbox(raw: object) -> BBox | None:
    if raw is None:
        return None
    try:
        (a, b) = raw  # type: ignore[misc]
        return BBox(Vec3(*map(float, a)), Vec3(*map(float, b)))
    except (TypeError, ValueError) as exc:
        raise CadError(f"bad bbox {raw!r}: expected [[x,y,z],[x,y,z]]") from exc


def _occ(raw: dict) -> Occurrence:
    return Occurrence(
        name=str(raw.get("name", raw["file"])),
        file=str(raw["file"]),
        bbox=_bbox(raw.get("bbox")),
        include_in_bom=bool(raw.get("include_in_bom", True)),
        reference_only=bool(raw.get("reference_only", False)),
        quantity_override=raw.get("quantity_override"),
        children=[_occ(c) for c in raw.get("children", [])],
    )


class FakeAdapter(CadAdapter):
    name = "fake"

    def __init__(self, model_dir: str | Path):
        self.root = Path(model_dir)
        if not self.root.is_dir():
            raise CadError(f"fake model folder not found: {self.root}")

    def _file(self, path: str | Path, suffix: str) -> Path:
        p = Path(path)
        return (p if p.is_absolute() else self.root / p).with_name(p.name + suffix)

    def read_assembly(self, path: str | Path) -> Assembly:
        f = self._file(Path(path).with_suffix(""), ".asm.yaml")
        if not f.exists():
            raise CadError(f"assembly not found: {f}")
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        return Assembly(file=str(path), occurrences=[_occ(o) for o in data.get("occurrences", [])])

    def read_part_props(self, path: str | Path) -> PartProps:
        f = self._file(path, ".yaml")
        data = yaml.safe_load(f.read_text(encoding="utf-8")) if f.exists() else {}
        data = data or {}
        return PartProps(
            **{k: str(data.get(k, "")) for k in _FIELDS},
            cots=bool(data.get("cots", False)),
            custom={str(k): str(v) for k, v in (data.get("custom") or {}).items()},
        )

    def write_part_props(self, path: str | Path, props: PartProps, dry_run: bool = False) -> dict[str, tuple[str, str]]:
        old = self.read_part_props(path)
        changes = {
            k: (getattr(old, k), getattr(props, k)) for k in _FIELDS if getattr(props, k) and getattr(old, k) != getattr(props, k)
        }
        if changes and not dry_run:
            f = self._file(path, ".yaml")
            data = yaml.safe_load(f.read_text(encoding="utf-8")) if f.exists() else {}
            data = data or {}
            for k, (_, new) in changes.items():
                data[k] = new
            f.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        return changes
