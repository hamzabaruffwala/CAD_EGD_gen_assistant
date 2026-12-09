"""report.json: the contract the Solv3D app reads after an AI draft."""

import json

from cad_egd.cli import main
from cad_egd.core.partspec import load_spec
from cad_egd.partgen.draft import run_draft
from cad_egd.report import SCHEMA, build_report, confidence, density_for, validate_report
from conftest import PLATE, SPACER

BUILD = {"freecad_version": "1.1.3",
         "measure": {"bbox": [[-45, -62, 0], [45, 62, 6]], "volume": 38020.0, "solids": 1, "valid": True}}


def files(tmp_path, *names):
    out = {}
    for k in names:
        p = tmp_path / f"part.{k}"
        p.write_text("x", encoding="utf-8")
        out[k] = p
    return out


def test_ready_report_shape(tmp_path):
    spec = load_spec(PLATE)
    f = files(tmp_path, "spec", "step", "stl", "drawing_pdf")
    r = build_report(tmp_path, spec, f, BUILD, {"passed": True, "items": []}, now="2026-12-09T10:00:00+00:00")
    assert r["schema"] == SCHEMA and r["status"] == "draft_ready"
    assert r["files"]["step"] == "part.step"  # relative to the report folder
    assert r["measured"] == {"size_mm": [90, 124, 6], "volume_cm3": 38.02, "solids": 1, "valid": True,
                             "solid_mass_g": 48.3}
    assert [a["name"] for a in r["assumptions"]] == ["mech_dx", "mech_dy", "plate_w", "plate_h"]
    assert r["confidence"]["level"] == "medium" and "4 assumed" in r["confidence"]["reasons"][0]
    assert r["open_questions"][0].startswith("Measure the coin-mech bolt pattern")
    assert r["open_questions"][-1].startswith("Confirm plate_h = 124")
    assert r["library_search"][0]["site"] == "Creality Cloud"
    assert r["approval"] == {"required": True, "approved": False}
    assert any(d["name"] == "win_h" and d["expr"] for d in r["dimensions"])
    json.dumps(r)
    assert validate_report(r, base=tmp_path) == []


def test_confidence_caps():
    spec = load_spec(PLATE)
    spec.review["confidence"] = "high"
    assert confidence(spec, "draft_ready")["level"] == "medium"
    assert confidence(spec, "check_failed")["level"] == "low"
    spacer = load_spec(SPACER)
    spacer.review["confidence"] = "low"
    assert confidence(spacer, "draft_ready") == {"level": "low", "requested": "low",
                                                 "reasons": ["2 assumed dimension(s) to confirm"]}
    assert confidence(None, "failed")["level"] == "low"


def test_check_failed_and_failed(tmp_path):
    spec = load_spec(PLATE)
    f = files(tmp_path, "spec", "step", "stl", "drawing_pdf")
    assert build_report(tmp_path, spec, f, BUILD, {"passed": False, "items": []})["status"] == "check_failed"
    r = build_report(tmp_path, None, {}, None, None, ["spec: bad"])
    assert r["status"] == "failed" and r["errors"] == ["spec: bad"] and validate_report(r) == []


def test_validate_report_problems(tmp_path):
    spec = load_spec(PLATE)
    r = build_report(tmp_path, spec, {"spec": tmp_path / "gone.yaml"}, BUILD, {"passed": True, "items": []})
    problems = validate_report(r, base=tmp_path)
    assert "draft_ready report has no files.step" in problems
    assert any("gone.yaml does not exist" in p for p in problems)
    r["approval"]["required"] = False
    assert any("approval.required" in p for p in validate_report(r))
    assert validate_report([]) == ["report is not a JSON object"]
    assert "'status' missing or not a str" in validate_report({k: v for k, v in r.items() if k != "status"})


def test_density():
    assert density_for("PETG black") == 1.27 and density_for("PLA+") == 1.24 and density_for("wood") is None


def test_draft_with_a_bad_spec_still_writes_a_report(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\nmaterial: PLA\nprocess: FDM\ndims: {}\nbase: {type: plate}\n", encoding="utf-8")
    report, path = run_draft(bad, tmp_path / "ai")
    assert report["status"] == "failed" and path.exists() and report["errors"][0].startswith("spec:")
    assert main(["part", "draft", str(bad), "--out", str(tmp_path / "ai2")]) == 1
    assert main(["part", "validate-report", str(tmp_path / "ai2" / "report.json")]) == 0
    assert "valid" in capsys.readouterr().out


def test_handoff_report(tmp_path, capsys):
    assert main(["part", "handoff", "--out", str(tmp_path), "--reason", "found on MakerWorld",
                 "--question", "Download it?", "--library", "MakerWorld|bracket|exact match|https://example.com/m/1",
                 "--job", "J-0042"]) == 0
    r = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert r["status"] == "needs_human" and r["handoff_reason"] == "found on MakerWorld" and r["job"] == "J-0042"
    assert r["library_search"] == [{"site": "MakerWorld", "query": "bracket", "result": "exact match",
                                    "url": "https://example.com/m/1"}]
    assert validate_report(r, base=tmp_path) == []
    del r["handoff_reason"]
    assert validate_report(r) == ["needs_human report has no handoff_reason"]
