"""Bill-of-materials logic that does not depend on any CAD program.

Lessons built in (from a real Solid Edge drawing set):

* Opposite-hand (mirrored) copies of a part are usually separate files, e.g. ``Bar_mir.par``. A BOM reads
  better with one row per part and the mirrored copies counted on it ("Qty 2"), so mirrored files are
  merged into their primary part's row by default.
* Fasteners and consumables are rarely modelled; they are added as extra rows after the modelled parts.
* Reference (context) parts drawn only to show where a subsystem sits are never counted.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass

from .model import Assembly, PartProps

DEFAULT_MIRROR_PATTERN = r"^(?P<base>.+?)_mir\d*(?P<ext>\.[A-Za-z0-9]+)$"


@dataclass
class BomRow:
    item: int
    name: str
    material: str
    qty: str
    source: str = ""  # part file leaf, or "" for added rows

    def as_tuple(self) -> tuple[int, str, str, str]:
        return (self.item, self.name, self.material, self.qty)


@dataclass
class ExtraRow:
    name: str
    material: str
    qty: str


def primary_of(leaf: str, pattern: str = DEFAULT_MIRROR_PATTERN) -> str | None:
    """Return the primary part's file name for a mirrored copy, or None if ``leaf`` is not a mirror."""
    m = re.match(pattern, leaf, flags=re.IGNORECASE)
    if not m:
        return None
    return m.group("base") + m.group("ext")


def build_bom(
    assembly: Assembly,
    props: dict[str, PartProps],
    extras: list[ExtraRow] | None = None,
    merge_mirrors: bool = True,
    mirror_pattern: str = DEFAULT_MIRROR_PATTERN,
    top_level_only: bool = True,
) -> list[BomRow]:
    """Count parts in ``assembly`` and return BOM rows in first-seen order.

    ``props`` is keyed by lower-case file leaf. Parts with no entry are listed by file name so nothing is
    silently dropped.
    """
    occs = assembly.occurrences if top_level_only else assembly.walk()
    counts: OrderedDict[str, int] = OrderedDict()
    for occ in occs:
        if occ.reference_only or not occ.include_in_bom:
            continue
        leaf = occ.leaf
        if merge_mirrors:
            prim = primary_of(leaf, mirror_pattern)
            if prim is not None:
                leaf = prim
        key = leaf.lower()
        counts[key] = counts.get(key, 0) + (occ.quantity_override or 1)

    rows: list[BomRow] = []
    for i, (key, n) in enumerate(counts.items(), start=1):
        p = props.get(key)
        name = p.title if p and p.title else key
        mat = p.material_text if p else ""
        rows.append(BomRow(i, name, mat, str(n), source=key))
    for extra in extras or []:
        rows.append(BomRow(len(rows) + 1, extra.name, extra.material, extra.qty))
    return rows
