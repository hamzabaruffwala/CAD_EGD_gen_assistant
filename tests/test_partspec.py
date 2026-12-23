import json

import pytest
import yaml

from cad_egd.core.partspec import SpecError, eval_expr, load_spec, parse_spec
from conftest import CLIP, KNOB, PLATE, SPACER, TEARDROP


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
    (lambda r: r["features"][0].update(type="spring"), "type must be one of"),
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


# ---- outline and revolve bases, slots, cutouts, pads, fillets, chamfers, mirrors

def test_new_examples_load_with_their_shapes():
    tear = load_spec(TEARDROP)
    assert tear.base.type == "profile" and tear.base.height == 4
    assert tear.expected_bbox() == ((pytest.approx(-10), pytest.approx(-10), 0.0), (pytest.approx(10), 28, 4))
    assert "base.outline" in next(a for a in tear.assumptions() if a["name"] == "tip")["used_by"]
    fil = next(f for f in tear.features if f.type == "fillet")
    assert fil.positions == [] and fil.edges == {"where": "top", "kind": "line"}
    clip = load_spec(CLIP)
    (lo, hi) = clip.expected_bbox()
    assert (lo[0], hi[0], hi[2]) == (-20, 20, 9)                   # base 3 + gusset pad 6
    plan = clip.plan()
    slot = next(f for f in plan["features"] if f["type"] == "slot")
    assert slot["outlines"][0][0][0] == "line" and slot["thru"]
    mirror = next(f for f in plan["features"] if f["type"] == "mirror")
    assert (mirror["plane"], mirror["keep"]) == ("yz", True)
    knob = load_spec(KNOB)
    assert knob.base.type == "revolve" and knob.plan()["base"]["height"] == pytest.approx(12, abs=1e-3)
    assert knob.expected_bbox()[1][0] == pytest.approx(15)


def _profile(**over):
    raw = minimal()
    raw["base"] = {"type": "profile", "thickness": "t", "outline": [["-w", 0], ["w", 0], [0, "d"]]}
    raw["features"] = []
    raw.update(over)
    return raw


def test_mirror_grows_the_box_and_copies_holes():
    raw = _profile()
    raw["features"] = [{"id": "h", "type": "hole", "diameter": "hole", "depth": "thru", "at": ["w / 2", "d / 4"]},
                       {"id": "m", "type": "mirror", "plane": "xz"}]
    s = parse_spec(raw)
    assert s.expected_bbox()[0][1] == pytest.approx(-30)            # the triangle mirrored below y = 0
    holes = s.expected_holes()
    assert [(h["x"], h["y"]) for h in holes] == [(20, 7.5), (20, -7.5)] and holes[1]["feature"] == "h (mirrored)"
    raw["features"][1]["keep"] = False
    s = parse_spec(raw)
    assert [(h["x"], h["y"]) for h in s.expected_holes()] == [(20, -7.5)]
    assert s.expected_bbox()[1][1] == pytest.approx(0)


def test_pads_and_slots_on_a_plate():
    raw = minimal()
    raw["features"] = [
        {"id": "s", "type": "slot", "length": "d / 2", "width": "hole", "depth": "thru", "angle": 30},
        {"id": "p", "type": "pad", "height": "t", "outline": [[0, 0], ["hole", 0], [0, "hole"]], "from": "bottom"},
        {"id": "c", "type": "cutout", "depth": "t / 2", "outline": [["-hole", "-hole"], ["hole", "-hole"], [0, "hole"]],
         "at": [["w / 4", 0], ["-w / 4", 0]]},
        {"id": "f", "type": "fillet", "radius": "hole / 4", "edges": "vertical"},
    ]
    s = parse_spec(raw)
    assert s.expected_bbox()[0][2] == -4                             # a pad under the plate
    c = next(f for f in s.features if f.id == "c")
    assert len(c.outlines()) == 2 and O_bbox_x(c.outlines()[0]) == pytest.approx(10)
    assert next(f for f in s.features if f.id == "f").edges == {"where": "vertical"}


def O_bbox_x(segs):
    from cad_egd.core import outline as O
    (x0, _), (x1, _) = O.bbox(segs)
    return (x0 + x1) / 2


@pytest.mark.parametrize("change, msg", [
    (lambda r: r["base"].update(outline=[[-5, 0], ["w", 0], [0, "d"]]), "bare number"),
    (lambda r: r["base"].update(outline=[["w", 0], ["w", 0], [0, "d"]]), "same point twice"),
    (lambda r: r["base"].pop("thickness"), "missing"),
    (lambda r: r.update(base={"type": "revolve", "profile": [["-w", 0], ["w", 0], ["w", "t"]]}), "r >= 0"),
    (lambda r: r.update(base={"type": "revolve", "profile": [[0, "t"], ["w", "t"], ["w", "d"]]}), "lowest z"),
    (lambda r: r.update(base={"type": "revolve", "profile": [[0, 0], ["w", 0], ["w", "t"]], "angle": 400}), "angle"),
    (lambda r: r["features"].append({"type": "fillet", "radius": "t", "edges": {"where": "sides"}}), "where must be"),
    (lambda r: r["features"].append({"type": "fillet", "radius": "t", "edges": "top", "at": [0, 0]}), "unknown keys"),
    (lambda r: r["features"].append({"type": "mirror", "plane": "xy"}), "yz"),
    (lambda r: r["features"].append({"type": "mirror", "plane": "yz", "keep": "yes"}), "keep is"),
    (lambda r: r["features"].append({"type": "slot", "length": "hole", "width": "t", "depth": "thru"}), "at least its width"),
    (lambda r: r["features"].append({"type": "cutout", "depth": "t", "outline": [[0, 0], ["w", 0], [0, "d"]]}),
     "use depth: thru"),
])
def test_new_spec_errors(change, msg):
    raw = _profile()
    change(raw)
    with pytest.raises(SpecError, match=msg):
        parse_spec(raw)


def test_slots_and_cutouts_must_stay_inside_a_plate():
    raw = minimal()
    raw["features"] = [{"type": "slot", "length": "d", "width": "hole", "depth": "thru", "at": ["w / 2", 0]}]
    with pytest.raises(SpecError, match="breaks out"):
        parse_spec(raw)
    raw["features"] = [{"type": "pad", "height": "t", "outline": [[0, 0], ["hole", 0], [0, "hole"]], "at": ["w * 3", 0]}]
    with pytest.raises(SpecError, match="doesn't touch"):
        parse_spec(raw)
