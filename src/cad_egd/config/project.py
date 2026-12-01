"""The project file (``cad-egd.yaml``) that drives a drawing set.

One YAML file holds everything a drawing set needs. Example::

    project: Workshop trolley
    cad: solidedge            # or "fake" for testing without CAD
    models: ./CAD             # folder the part paths below are relative to
    standards: { projection: first-angle, units: mm }
    output: { profile: report-a4 }   # text sizes for sheets that get shrunk into a report

    parts:
      - file: Cross member.par
        title: Cross member
        material_text: 6061 Aluminium SHS 30 x 30
        notes: [Welded between the side rails]

    fasteners:                # BOM rows for things that are not modelled
      - sheet: T-101
        name: End cap 30 x 30 SHS
        material: Polyethylene
        qty: 4

    drawings:
      - num: T-101
        title: Frame exploded view and BOM
        type: exploded        # assembly | exploded | section | parts
        source: Trolley frame.asm
        build: yes            # yes | hand (keep your hand-edited draft, resize text only) | no
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..core.bom import ExtraRow
from ..core.model import PartProps

DRAWING_TYPES = {"assembly", "exploded", "section", "parts"}
BUILD_MODES = {"yes", "hand", "no"}
OUTPUT_PROFILES = {
    # text heights in metres on the sheet. "report-a4": A2/A3 sheets shrunk to fit an A4 report page, the
    # sizes that stayed legible on a laptop screen in practice.
    "plain": {"dimension": 0.0035, "notes": 0.0035, "labels": 0.0035, "bom": 0.0035, "balloons": 0.0035},
    "report-a4": {"dimension": 0.007, "notes": 0.005, "labels": 0.007, "bom": 0.0045, "balloons": 0.007},
}


class ConfigError(ValueError):
    pass


@dataclass
class PartEntry:
    file: str
    props: PartProps
    notes: list[str] = field(default_factory=list)


@dataclass
class DrawingEntry:
    num: str
    title: str
    type: str
    source: str
    build: str = "yes"
    notes: list[str] = field(default_factory=list)


@dataclass
class Project:
    name: str
    cad: str
    models: Path
    projection: str
    profile: str
    parts: list[PartEntry]
    fasteners: dict[str, list[ExtraRow]]
    drawings: list[DrawingEntry]
    base_dir: Path

    def props_by_leaf(self) -> dict[str, PartProps]:
        return {Path(p.file).name.lower(): p.props for p in self.parts}

    def text_sizes(self) -> dict[str, float]:
        return dict(OUTPUT_PROFILES[self.profile])


def _req(d: dict, key: str, where: str):
    if key not in d or d[key] in (None, ""):
        raise ConfigError(f"{where}: '{key}' is required")
    return d[key]


def load_project(path: str | Path) -> Project:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: not valid YAML ({exc})") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a mapping at the top level")
    base = path.parent

    parts = []
    for i, p in enumerate(raw.get("parts") or [], start=1):
        where = f"parts[{i}]"
        parts.append(PartEntry(
            file=str(_req(p, "file", where)),
            props=PartProps(
                title=str(p.get("title", "")),
                doc_number=str(p.get("doc_number", "")),
                material_text=str(p.get("material_text", "")),
                cad_material=str(p.get("cad_material", "")),
                cots=bool(p.get("cots", False)),
            ),
            notes=[str(n) for n in p.get("notes") or []],
        ))
    seen: set[str] = set()
    for p in parts:
        k = Path(p.file).name.lower()
        if k in seen:
            raise ConfigError(f"parts: '{p.file}' is listed twice")
        seen.add(k)

    fasteners: dict[str, list[ExtraRow]] = {}
    for i, f in enumerate(raw.get("fasteners") or [], start=1):
        where = f"fasteners[{i}]"
        fasteners.setdefault(str(_req(f, "sheet", where)), []).append(
            ExtraRow(str(_req(f, "name", where)), str(f.get("material", "")), str(_req(f, "qty", where)))
        )

    drawings = []
    nums: set[str] = set()
    for i, d in enumerate(raw.get("drawings") or [], start=1):
        where = f"drawings[{i}]"
        kind = str(_req(d, "type", where))
        if kind not in DRAWING_TYPES:
            raise ConfigError(f"{where}: type '{kind}' is not one of {sorted(DRAWING_TYPES)}")
        build = d.get("build", "yes")
        build = {True: "yes", False: "no"}.get(build, str(build))
        if build not in BUILD_MODES:
            raise ConfigError(f"{where}: build '{build}' is not one of {sorted(BUILD_MODES)}")
        num = str(_req(d, "num", where))
        if num in nums:
            raise ConfigError(f"{where}: drawing number '{num}' is used twice")
        nums.add(num)
        drawings.append(DrawingEntry(num, str(_req(d, "title", where)), kind, str(_req(d, "source", where)), build,
                                     [str(n) for n in d.get("notes") or []]))

    std = raw.get("standards") or {}
    projection = str(std.get("projection", "first-angle"))
    if projection not in {"first-angle", "third-angle"}:
        raise ConfigError(f"standards.projection '{projection}' must be first-angle or third-angle")
    profile = str((raw.get("output") or {}).get("profile", "plain"))
    if profile not in OUTPUT_PROFILES:
        raise ConfigError(f"output.profile '{profile}' is not one of {sorted(OUTPUT_PROFILES)}")

    return Project(
        name=str(raw.get("project", path.stem)),
        cad=str(raw.get("cad", "fake")),
        models=(base / str(raw.get("models", "."))).resolve(),
        projection=projection,
        profile=profile,
        parts=parts,
        fasteners=fasteners,
        drawings=drawings,
        base_dir=base,
    )
