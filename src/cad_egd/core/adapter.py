"""The interface every CAD adapter implements.

Kept deliberately small for M0/M1 (reading models and writing part properties). Drawing operations
(views, dimensions, parts lists, export) are added in M2 behind the same pattern.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from .model import Assembly, PartProps


class CadError(RuntimeError):
    """Raised when the CAD program refuses or fails an operation."""


class CadAdapter(ABC):
    #: short identifier used in config files and the CLI, e.g. "solidedge"
    name: str = "abstract"

    @abstractmethod
    def read_assembly(self, path: str | Path) -> Assembly:
        """Load an assembly and return its occurrences with bounding boxes (assembly coordinates)."""

    @abstractmethod
    def read_part_props(self, path: str | Path) -> PartProps:
        """Read the drawing-relevant properties of one part file."""

    @abstractmethod
    def write_part_props(self, path: str | Path, props: PartProps, dry_run: bool = False) -> dict[str, tuple[str, str]]:
        """Write properties to a part file.

        Returns the changes as ``{field: (old, new)}``. With ``dry_run`` nothing is written; callers use this
        to show the user what would change before touching their files.
        """

    def close(self) -> None:  # noqa: B027 - optional hook, default no-op  # pragma: no cover
        """Release the CAD session, if any."""

    def __enter__(self) -> CadAdapter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
