from cad_egd.adapters.fake import FakeAdapter
from cad_egd.cli import main
from cad_egd.config.project import load_project
from cad_egd.core.model import PartProps


def test_fake_adapter_reads_assembly(sample):
    p = load_project(sample)
    asm = FakeAdapter(p.models).read_assembly(p.models / "Cart frame.asm")
    assert len(asm.occurrences) == 11
    s = asm.bbox().size
    assert (round(s.x, 3), round(s.y, 3), round(s.z, 3)) == (1.2, 0.6, 0.132)  # floor slab (reference) left out
    assert round(asm.bbox(include_reference=True).size.x, 3) == 1.6


def test_props_dry_run_then_apply(sample):
    p = load_project(sample)
    cad = FakeAdapter(p.models)
    rail = p.models / "Side rail.par"
    want = PartProps(title="Side rail", material_text="6061 Aluminium SHS 30 x 30")
    assert cad.write_part_props(rail, want, dry_run=True) == {
        "material_text": ("Aluminium SHS 30 x 30", "6061 Aluminium SHS 30 x 30")
    }
    assert cad.read_part_props(rail).material_text == "Aluminium SHS 30 x 30"  # dry run wrote nothing
    cad.write_part_props(rail, want)
    assert cad.read_part_props(rail).material_text == "6061 Aluminium SHS 30 x 30"


def test_cli_check_bom_props_inspect(sample, capsys):
    assert main(["check", str(sample)]) == 0
    assert "4 parts, 3 drawings" in capsys.readouterr().out

    assert main(["bom", str(sample), "F-001"]) == 0
    out = capsys.readouterr().out
    assert "Side rail" in out and "M8 nyloc nut" in out
    side = next(line for line in out.splitlines() if "Side rail" in line)
    assert side.rstrip().endswith("2")  # opposite-hand copy merged
    assert "Floor" not in out

    assert main(["props", str(sample)]) == 0
    out = capsys.readouterr().out
    assert "2 properties would change" in out
    assert main(["props", str(sample), "--apply"]) == 0
    assert main(["props", str(sample)]) == 0
    assert "0 properties would change" in capsys.readouterr().out.splitlines()[-1]

    assert main(["inspect", str(sample), "Cart frame.asm"]) == 0
    assert "1200 x 600 x 132 mm" in capsys.readouterr().out


def test_cli_errors(tmp_path, capsys):
    bad = tmp_path / "cad-egd.yaml"
    bad.write_text("drawings: [{num: A, title: t, type: nope, source: s}]", encoding="utf-8")
    assert main(["check", str(bad)]) == 1
    assert "error:" in capsys.readouterr().err
