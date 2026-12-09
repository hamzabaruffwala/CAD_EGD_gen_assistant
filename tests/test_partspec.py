import json

import pytest
import yaml

from cad_egd.core.partspec import SpecError, eval_expr, load_spec, parse_spec
from conftest import PLATE, SPACER


def minimal(**over):
    raw = {
        "name": "Test plate", "material": "PLA", "process": "FDM",
        "dims": {"w": {"value": 40, "prov": "read", "source": "sketch"},
                 "d": {"value": 30, "prov": "read", "source": "sketch"},
                 "t": {"value": 4, "prov": "derived", "source": "stiff enough"},
                 "hole": {"value": 3.4, "prov": "derived", "source": "M3 clearance"},
                 "dx": {"value": 30, "prov": "assumed", "source": "photo"},
                 "dy": {"expr": "d - 10", "prov": "derived"}},
        "base": {"type": "plate", "width": "w", "depth": "d", "thickness": "t"},
        "features": [{"id": "holes", "type": "hole", "diameter": "hole", "depth": "thru",
                      "pattern": {"type": "rect", "dx": "dx", "dy": "dy"}}],
    }
    raw.update(over)
    return raw


def test_examples_load_with_provenance():
    s = load_spec(PLATE)
    assert s.base.p("width") == 90 and s.dims["win_h"].value == pytest.approx(83.7)
    assert s.dims["win_h"].source.startswith("window mirrored")
    names = [a["name"] for a in s.assumptions()]
    assert names == ["mech_dx", "mech_dy", "plate_w", "plate_h"]
    assert next(a for a in s.assumptions() if a["name"] == "mech_dx")["used_by"] == ["cabinet-bolts"]
    feats = {f.id: f for f in s.features}
    assert feats["cabinet-bolts"].needs_confirm and not feats["reader-screws"].needs_confirm
    assert len(feats["reader-screws"].positions) == 4
    assert s.warnings == []
    sp = load_spec(SPACER)
    assert sp.expected_bbox()[1][2] == 14  # 8 mm flange + 6 mm boss
    bolts = next(f for f in sp.features if f.id == "bolts")
    assert bolts.positions[0] == pytest.approx((15.556, 15.556), abs=1e-3)


def test_plan_is_numeric_json():
    plan = load_spec(PLATE).plan()
    json.dumps(plan)
    f = next(f for f in plan["features"] if f["id"] == "reader-screws")
    assert f["countersink"] == {"diameter": 9.2, "angle": 90.0, "recess": 0.3}
    assert f["thru"] is True and f["diameter"] == 4.8


def test_derived_from_assumed_is_flagged():
    s = parse_spec(minimal(dims={**minimal()["dims"], "half": {"expr": "dx / 2", "prov": "derived"}}))
    d = s.dims["half"]
    assert d.value == 15 and d.needs_confirm and d.as_dict()["depends_on_assumed"] == ["dx"]
    assert s.dims["dy"].value == 20 and not s.dims["dy"].needs_confirm


def test_json_spec(tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps(minimal()), encoding="utf-8")
    assert load_spec(f).name == "Test plate"


def test_inline_dims_count_as_assumptions():
    raw = minimal()
    raw["base"]["corner_radius"] = {"value": 2, "prov": "assumed", "source": "looks nice"}
    s = parse_spec(raw)
    assert any(a["name"] == "base.corner_radius" for a in s.assumptions())


@pytest.mark.parametrize("change, msg", [
    (lambda r: r["base"].update(width=40), "bare number"),
    (lambda r: r["dims"].update(w={"value": 40, "prov": "read"}), "needs a source"),
    (lambda r: r["dims"].update(w={"value": 40, "prov": "guessed", "source": "x"}), "prov must be one of"),
    (lambda r: r["dims"].update(w={"expr": "d * 2", "prov": "read"}), "set prov: derived"),
    (lambda r: r["dims"].update(w={"expr": "40 + 2", "prov": "derived"}), "uses no dims"),
    (lambda r: r["dims"].update(w={"expr": "d + 1", "prov": "derived"}, d={"expr": "w - 1", "prov": "derived"}), "circular"),
    (lambda r: r["dims"].update(w={"expr": "nope * 2", "prov": "derived"}), "unknown dim 'nope'"),
    (lambda r: r["dims"].update(w={"expr": "d.__class__", "prov": "derived"}), "only arithmetic"),
    (lambda r: r["base"].update(width="w * 0 + missing"), "unknown dim"),
    (lambda r: r["features"][0].update(diameter="7"), "uses no dims"),
    (lambda r: r["features"][0].update(type="slot"), "type must be one of"),
    (lambda r: r["features"][0].update(colour="red"), "unknown keys"),
    (lambda r: r["features"][0]["pattern"].update(dx="w"), "breaks out of the base"),
    (lambda r: r["features"][0].update(countersink={"diameter": "hole"}), "larger than the hole"),
    (lambda r: r["features"][0].update(depth="t * 2"), "use depth: thru"),
    (lambda r: r["features"].append(dict(r["features"][0])), "used twice"),
    (lambda r: r.update(process="welding"), "process"),
    (lambda r: r.update(units="inch"), "only mm"),
    (lambda r: r.update(schema="cad-egd/partspec@9"), "not supported"),
    (lambda r: r.update(review={"confidence": "certain"}), "review.confidence"),
    (lambda r: r["base"].update(type="sphere"), "base.type"),
    (lambda r: r["base"].update(corner_radius="d"), "corner_radius"),
])
def test_spec_errors(change, msg):
    raw = minimal()
    change(raw)
    with pytest.raises(SpecError, match=msg):
        parse_spec(raw)


def test_thin_wall_warns_not_fails():
    raw = minimal()
    raw["dims"]["dx"] = {"value": 35.5, "prov": "assumed", "source": "photo"}
    s = parse_spec(raw)
    assert any("wall" in w for w in s.warnings)


def test_positions_zero_and_lists():
    raw = minimal()
    raw["features"] = [{"type": "hole", "diameter": "hole", "depth": "thru", "at": [[0, 0], ["dx / 2", "-dy / 2"]]},
                       {"type": "boss", "diameter": "hole", "height": "t", "from": "bottom",
                        "at": [0, 0], "pattern": {"type": "linear", "count": 3, "dx": "hole"}}]
    s = parse_spec(raw)
    assert s.features[0].positions == [(0, 0), (15, -10)]
    assert s.features[1].positions == [(0, 0), (3.4, 0), (6.8, 0)]
    assert s.expected_bbox()[0][2] == -4


def test_eval_expr_functions():
    assert eval_expr("max(a, 2) + sqrt(16) - cos(0)", {"a": 1}) == 5


def test_yaml_errors_name_the_file(tmp_path):
    f = tmp_path / "bad.yaml"
    f.write_text(yaml.safe_dump(minimal(units="cm")), encoding="utf-8")
    with pytest.raises(SpecError, match="bad.yaml: units"):
        load_spec(f)
