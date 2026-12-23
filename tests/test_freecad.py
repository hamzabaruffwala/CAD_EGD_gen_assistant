"""Real FreeCAD runs (skipped when FreeCAD is not installed). Run with ``pytest -m freecad``."""

import shutil

import pytest

from cad_egd.adapters.freecad import FreeCADAdapter
from cad_egd.cli import main
from cad_egd.core.adapter import CadError
from cad_egd.core.model import PartProps
from cad_egd.core.partspec import load_spec
from cad_egd.drawing import techdraw_part as tp
from cad_egd.partgen import freecad_build as fb
from conftest import CLIP, KNOB, PLATE, SPACER, TEARDROP

pytestmark = pytest.mark.freecad


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("plate")
    spec = load_spec(PLATE)
    return spec, fb.build(spec, out), out


def test_build_writes_valid_files(built):
    spec, r, out = built
    for k in ("step", "stl", "fcstd"):
        assert (out / f"reader-adapter-plate.{ 'FCStd' if k == 'fcstd' else k}").stat().st_size > 1000
    m = r["measure"]
    assert m["solids"] == 1 and m["valid"]
    assert m["bbox"] == [pytest.approx([-45, -62, 0], abs=1e-3), pytest.approx([45, 62, 6], abs=1e-3)]
    assert 37_000 < m["volume"] < 39_000


def test_check_passes_on_step_and_fails_on_other_spec(built):
    spec, r, _ = built
    res = fb.check(spec, r["files"]["step"])
    assert res.passed, [i for i in res.items if not i.ok]
    other = load_spec(SPACER)
    assert not fb.check(other, r["files"]["step"]).passed


def test_round_spacer_builds_and_checks(tmp_path):
    spec = load_spec(SPACER)
    r = fb.build(spec, tmp_path)
    assert fb.check(spec, r["files"]["step"]).passed
    cones_or_cyls = r["measure"]["cylinders"]
    assert any(abs(c["radius"] - 4.25) < 1e-6 for c in cones_or_cyls)  # counterbores


def test_projection_and_drawing(built, tmp_path):
    spec, r, _ = built
    views = tp.project(r["files"]["step"])["views"]
    assert set(views) == {"front", "plan", "end", "iso"}
    assert views["plan"]["bbox"] == [pytest.approx([-45, -62], abs=1e-3), pytest.approx([45, 62], abs=1e-3)]
    assert views["front"]["bbox"][1][1] == pytest.approx(6, abs=1e-3)
    files = tp.drawing(spec, r["files"]["step"], tmp_path, "plate", date="2026-12-09")
    svg = (tmp_path / "plate-drawing.svg").read_text(encoding="utf-8")
    assert "CONFIRM BEFORE PRINTING" in svg and files["drawing_pdf"].endswith(".pdf")


def test_adapter_reads_step_and_fcstd_props(built, tmp_path):
    _, r, out = built
    fc = FreeCADAdapter(out)
    asm = fc.read_assembly("reader-adapter-plate.step")
    assert len(asm.occurrences) == 1
    assert round(asm.bbox().size.x, 4) == 0.09  # metres, like every adapter
    doc = tmp_path / "p.FCStd"
    shutil.copy(r["files"]["fcstd"], doc)
    props = fc.read_part_props(doc)
    assert props.title == "Reader adapter plate" and props.material_text == "PETG"
    want = PartProps(title="Reader plate v2", material_text="PETG black")
    assert set(fc.write_part_props(doc, want, dry_run=True)) == {"title", "material_text"}
    assert fc.read_part_props(doc).title == "Reader adapter plate"
    fc.write_part_props(doc, want)
    assert fc.read_part_props(doc).material_text == "PETG black"
    with pytest.raises(CadError, match="only FreeCAD"):
        fc.write_part_props(r["files"]["step"], want)


def test_cli_part_commands(tmp_path, capsys):
    assert main(["part", "build", str(PLATE), "--out", str(tmp_path)]) == 0
    assert "4 assumed dim(s)" in capsys.readouterr().out
    step = tmp_path / "reader-adapter-plate.step"
    assert main(["part", "check", str(PLATE), str(step)]) == 0
    assert capsys.readouterr().out.strip().endswith("PASS")
    assert main(["part", "check", str(SPACER), str(step)]) == 3
    assert main(["part", "drawing", str(step), "--out", str(tmp_path / "d"), "--sheet", "A3"]) == 0
    assert (tmp_path / "d" / "reader-adapter-plate-drawing.pdf").exists()


def test_draft_end_to_end(tmp_path, capsys):
    from cad_egd.partgen.draft import run_draft
    from cad_egd.report import validate_report

    report, path = run_draft(PLATE, tmp_path / "ai")
    assert report["status"] == "draft_ready", report["errors"]
    assert validate_report(report, base=path.parent) == []
    assert set(report["files"]) == {"spec", "step", "stl", "fcstd", "drawing_svg", "drawing_pdf", "concept_svg", "concept_pdf",
                                    "creality_3mf"}
    assert report["check"]["passed"] and report["tool"]["engine_version"].startswith("1.")
    assert main(["part", "draft", str(SPACER), "--out", str(tmp_path / "ai2")]) == 0
    assert "draft_ready" in capsys.readouterr().out


@pytest.mark.parametrize("path, volume", [(TEARDROP, (1550, 1700)), (CLIP, (2560, 2660)), (KNOB, (5500, 7500))])
def test_outline_revolve_and_ordered_features_build_and_check(tmp_path, path, volume):
    spec = load_spec(path)
    r = fb.build(spec, tmp_path)
    m = r["measure"]
    assert m["solids"] == 1 and m["valid"]
    assert volume[0] < m["volume"] < volume[1]
    res = fb.check(spec, r["files"]["step"])
    assert res.passed, [i for i in res.items if not i.ok]
    files = tp.drawing(spec, r["files"]["step"], tmp_path, "part", date="2026-12-23")
    assert files["drawing_pdf"].endswith(".pdf") and (tmp_path / "part-drawing.svg").stat().st_size > 1000


def test_a_mirror_keeps_one_sided_cuts_on_both_sides(tmp_path):
    spec = load_spec(CLIP)
    m = fb.measure(fb.build(spec, tmp_path)["files"]["step"])
    ends = sorted((round(c["x"], 3), round(c["y"], 3)) for c in m["cylinders"] if c.get("vertical"))
    assert ends == [(-12, -5.5), (-12, 5.5), (12, -5.5), (12, 5.5)]     # the slot's round ends, both sides
