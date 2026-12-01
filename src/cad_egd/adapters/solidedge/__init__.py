"""Solid Edge adapter (Windows only, needs a licensed Solid Edge and ``pip install cad-egd-gen-assistant[solidedge]``).

Status: M0 skeleton. Part properties are implemented through Solid Edge's file-properties component,
which does not start Solid Edge at all and proved the most reliable route on a real project (opening
several part files in one Solid Edge session to edit properties failed intermittently). Reading
assemblies arrives in M1. See docs/solid-edge-pitfalls.md for the API behaviour this code works around.
"""

from __future__ import annotations

import sys
from pathlib import Path

from ...core.adapter import CadAdapter, CadError
from ...core.model import Assembly, PartProps

#: Where each PartProps field lives in a Solid Edge file: (property set, property name).
#: "Material Spec" and "Part Name" are custom properties the drawing templates' parts lists read;
#: change them here (or in the project config, from M1) if your templates use other names.
DEFAULT_PROPERTY_MAP: dict[str, tuple[str, str]] = {
    "title": ("SummaryInformation", "Title"),
    "doc_number": ("ProjectInformation", "Document Number"),
    "material_text": ("Custom", "Material Spec"),
}


def _dispatch(progid: str):
    if sys.platform != "win32":
        raise CadError("the Solid Edge adapter only runs on Windows")
    try:
        import win32com.client  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - depends on the machine
        raise CadError("pywin32 is missing: pip install cad-egd-gen-assistant[solidedge]") from exc
    try:
        return win32com.client.Dispatch(progid)
    except Exception as exc:  # pragma: no cover - depends on the machine
        raise CadError(f"could not start {progid}: is Solid Edge installed?") from exc


class SolidEdgeAdapter(CadAdapter):
    name = "solidedge"

    def __init__(self, property_map: dict[str, tuple[str, str]] | None = None):
        self.property_map = dict(DEFAULT_PROPERTY_MAP if property_map is None else property_map)

    # ---- part properties (no Solid Edge session needed) ----
    def _open_props(self, path: str | Path, read_only: bool):
        # Open(filename) is the call verified on Solid Edge 2024; read-only access is honoured by never
        # calling Save() on the read path.
        fp = _dispatch("SolidEdge.FileProperties")
        fp.Open(str(Path(path).resolve()))
        return fp

    def read_part_props(self, path: str | Path) -> PartProps:
        fp = self._open_props(path, True)
        try:
            out = PartProps()
            for field_name, (pset, pname) in self.property_map.items():
                try:
                    setattr(out, field_name, str(fp.Item(pset).Item(pname).Value))
                except Exception:  # property absent in this file
                    pass
            return out
        finally:
            fp.Close()

    def write_part_props(self, path: str | Path, props: PartProps, dry_run: bool = False) -> dict[str, tuple[str, str]]:
        old = self.read_part_props(path)
        changes = {
            f: (getattr(old, f), getattr(props, f))
            for f in self.property_map
            if getattr(props, f) and getattr(old, f) != getattr(props, f)
        }
        if not changes or dry_run:
            return changes
        fp = self._open_props(path, False)
        try:
            for f, (_, new) in changes.items():
                pset, pname = self.property_map[f]
                props_set = fp.Item(pset)
                try:
                    props_set.Item(pname).Value = new
                except Exception:
                    props_set.Add(pname, new)
            fp.Save()
        finally:
            fp.Close()
        return changes

    # ---- models (M1) ----
    def read_assembly(self, path: str | Path) -> Assembly:
        raise NotImplementedError("reading Solid Edge assemblies arrives in milestone M1")
