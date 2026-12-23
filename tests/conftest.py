import shutil
from pathlib import Path

import pytest

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample-project"


@pytest.fixture
def sample(tmp_path: Path) -> Path:
    """A writable copy of the sample project; returns the path of its cad-egd.yaml."""
    dst = tmp_path / "sample-project"
    shutil.copytree(SAMPLE, dst)
    return dst / "cad-egd.yaml"


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PLATE = EXAMPLES / "print-parts" / "reader-adapter-plate.yaml"
SPACER = EXAMPLES / "print-parts" / "round-spacer.yaml"
TEARDROP = EXAMPLES / "print-parts" / "teardrop-pin.yaml"
CLIP = EXAMPLES / "print-parts" / "strap-clip.yaml"
KNOB = EXAMPLES / "print-parts" / "turned-knob.yaml"


def pytest_collection_modifyitems(config, items):
    """Skip FreeCAD tests on machines (and CI) without FreeCAD."""
    from cad_egd.adapters.freecad.runtime import find_python

    if find_python() is not None:
        return
    skip = pytest.mark.skip(reason="FreeCAD not installed (set CAD_EGD_FREECAD_PYTHON)")
    for item in items:
        if "freecad" in item.keywords:
            item.add_marker(skip)
