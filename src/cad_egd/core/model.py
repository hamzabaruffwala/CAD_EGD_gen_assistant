"""CAD-neutral data model.

Every adapter (Solid Edge, SolidWorks, the in-memory fake) translates its own objects into these
classes, so the drawing, review and part-creation layers never touch a CAD API directly.

Units: metres, kilograms and radians throughout (SI), matching the Solid Edge and SolidWorks APIs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import PurePath


@dataclass(frozen=True)
class Vec3:
    x: float
    y: float
    z: float

    def __add__(self, other: Vec3) -> Vec3:
        return Vec3(self.x + other.x, self.y + other.y, self.z + other.z)

    def __sub__(self, other: Vec3) -> Vec3:
        return Vec3(self.x - other.x, self.y - other.y, self.z - other.z)


@dataclass(frozen=True)
class BBox:
    """Axis-aligned bounding box in the coordinates of the containing assembly."""

    lo: Vec3
    hi: Vec3

    @property
    def size(self) -> Vec3:
        return self.hi - self.lo

    @property
    def centre(self) -> Vec3:
        return Vec3((self.lo.x + self.hi.x) / 2, (self.lo.y + self.hi.y) / 2, (self.lo.z + self.hi.z) / 2)

    def corners(self) -> list[Vec3]:
        return [Vec3(x, y, z) for x in (self.lo.x, self.hi.x) for y in (self.lo.y, self.hi.y) for z in (self.lo.z, self.hi.z)]

    def union(self, other: BBox) -> BBox:
        return BBox(
            Vec3(min(self.lo.x, other.lo.x), min(self.lo.y, other.lo.y), min(self.lo.z, other.lo.z)),
            Vec3(max(self.hi.x, other.hi.x), max(self.hi.y, other.hi.y), max(self.hi.z, other.hi.z)),
        )


class DocKind(str, Enum):
    PART = "part"
    SHEET_METAL = "sheet_metal"
    ASSEMBLY = "assembly"
    DRAFT = "draft"


@dataclass
class PartProps:
    """The properties a drawing set needs from each part file.

    ``material_text`` is what the BOM prints (e.g. "6061 Aluminium SHS 30 x 30"); ``cad_material`` is the
    CAD program's material-table entry used for mass properties and colour (e.g. "Aluminum 6061").
    """

    title: str = ""
    doc_number: str = ""
    material_text: str = ""
    cad_material: str = ""
    cots: bool = False
    custom: dict[str, str] = field(default_factory=dict)


@dataclass
class Occurrence:
    """One placed instance of a part or sub-assembly inside an assembly."""

    name: str
    file: str
    bbox: BBox | None = None
    include_in_bom: bool = True
    reference_only: bool = False  # drawn as context (thin/grey lines), never in this sheet's BOM
    quantity_override: int | None = None
    children: list[Occurrence] = field(default_factory=list)

    @property
    def leaf(self) -> str:
        return PurePath(self.file.replace("\\", "/")).name


@dataclass
class Assembly:
    file: str
    occurrences: list[Occurrence] = field(default_factory=list)

    def walk(self) -> list[Occurrence]:
        """All occurrences, depth first."""
        out: list[Occurrence] = []
        stack = list(reversed(self.occurrences))
        while stack:
            occ = stack.pop()
            out.append(occ)
            stack.extend(reversed(occ.children))
        return out

    def bbox(self, include_reference: bool = False) -> BBox | None:
        """Overall box of the occurrences; reference-only parts (floors, context) are left out by default."""
        boxes = [o.bbox for o in self.walk() if o.bbox is not None and (include_reference or not o.reference_only)]
        if not boxes:
            return None
        box = boxes[0]
        for b in boxes[1:]:
            box = box.union(b)
        return box
