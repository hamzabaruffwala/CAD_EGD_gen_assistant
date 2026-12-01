import pytest

from cad_egd.config.project import ConfigError, load_project


def test_sample_project_loads(sample):
    p = load_project(sample)
    assert p.name == "Sample cart frame"
    assert p.cad == "fake"
    assert [d.num for d in p.drawings] == ["F-000", "F-001", "F-010"]
    assert p.text_sizes()["dimension"] == pytest.approx(0.007)
    assert "side rail.par" in p.props_by_leaf()


@pytest.mark.parametrize("bad, msg", [
    ("drawings: [{num: A, title: t, type: sketch, source: s}]", "type 'sketch'"),
    ("drawings: [{num: A, title: t, type: parts, source: s, build: maybe}]", "build 'maybe'"),
    ("drawings: [{num: A, title: t, type: parts, source: s}, {num: A, title: u, type: parts, source: s}]", "used twice"),
    ("parts: [{title: no file}]", "'file' is required"),
    ("parts: [{file: A.par}, {file: a.PAR}]", "listed twice"),
    ("standards: {projection: second-angle}", "first-angle or third-angle"),
    ("output: {profile: huge}", "output.profile"),
    ("- just a list", "mapping"),
])
def test_config_errors(tmp_path, bad, msg):
    f = tmp_path / "cad-egd.yaml"
    f.write_text(bad, encoding="utf-8")
    with pytest.raises(ConfigError, match=msg):
        load_project(f)


def test_build_true_false_are_accepted(tmp_path):
    f = tmp_path / "cad-egd.yaml"
    f.write_text("drawings: [{num: A, title: t, type: parts, source: s, build: no}]", encoding="utf-8")
    assert load_project(f).drawings[0].build == "no"
