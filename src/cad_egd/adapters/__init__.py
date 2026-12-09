"""CAD adapters. ``get_adapter`` picks one from the project file's ``cad`` setting."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.adapter import CadAdapter, CadError

if TYPE_CHECKING:
    from ..config.project import Project


def get_adapter(project: Project) -> CadAdapter:
    if project.cad == "fake":
        from .fake import FakeAdapter

        return FakeAdapter(project.models)
    if project.cad == "solidedge":
        from .solidedge import SolidEdgeAdapter

        return SolidEdgeAdapter()
    if project.cad == "freecad":
        from .freecad import FreeCADAdapter

        return FreeCADAdapter(project.models)
    raise CadError(f"unknown cad '{project.cad}' (supported: fake, solidedge, freecad; solidworks is planned)")
