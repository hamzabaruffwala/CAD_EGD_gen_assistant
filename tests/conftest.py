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
