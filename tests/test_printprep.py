"""STL reading and the Creality Print project writer: unzip the 3MF and check its structure."""

import json
import struct
import xml.etree.ElementTree as ET
import zipfile

import pytest

from cad_egd.cli import main
from cad_egd.printprep import creality3mf as c3
from cad_egd.printprep.stl import box, read_stl, write_ascii_stl

CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
PROD = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"


def write_binary_stl(path, mesh):
    v = mesh.vertices
    data = bytearray(80) + struct.pack("<I", len(mesh.faces))
    for a, b, c in mesh.faces:
        data += struct.pack("<12fH", 0, 0, 0, *v[a], *v[b], *v[c], 0)
    path.write_bytes(bytes(data))


def test_stl_binary_and_ascii(tmp_path):
    cube = box(10, 10, 10)
    assert cube.volume() == pytest.approx(1000)
    write_binary_stl(tmp_path / "b.stl", cube)
    write_ascii_stl(tmp_path / "a.stl", cube)
    for name in ("a.stl", "b.stl"):
        m = read_stl(tmp_path / name)
        assert len(m.vertices) == 8 and len(m.faces) == 12
        assert m.volume() == pytest.approx(1000)
        assert m.bounds() == ((0, 0, 0), (10, 10, 10))
    (tmp_path / "x.stl").write_text("not a mesh", encoding="ascii")
    with pytest.raises(ValueError, match="not an STL"):
        read_stl(tmp_path / "x.stl")


def two_colour_project():
    base = box(40, 15, 3, z0=0)
    letters = box(30, 8, 1.2, x0=5, y0=3.5, z0=3)
    return c3.Project(
        [c3.PrintObject("Name tag", [c3.Part(base, 4, "base"), c3.Part(letters, 1, "letters")]),
         c3.PrintObject("Spare", [c3.Part(box(20, 20, 5, x0=100, y0=100, z0=7), 2)])],
        process={"wall_loops": "4", "brim_type": "no_brim", "outer_wall_speed": "60"}, title="Test & tags",
        flush_scale={(4, 1): 1.5})


def test_project_structure(tmp_path):
    out = tmp_path / "p.3mf"
    template = c3.load_template()
    base_flush = float(template["flush_volumes_matrix"][3 * 4 + 0])
    cfg = c3.write_project(out, two_colour_project(), today="2026-12-09")
    z = zipfile.ZipFile(out)
    names = z.namelist()
    assert names[:4] == ["[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model", "3D/_rels/3dmodel.model.rels"]
    assert {"3D/Objects/object_1.model", "3D/Objects/object_2.model", "Metadata/model_settings.config",
            "Metadata/project_settings.config", "Metadata/creality.config"} <= set(names)

    # main model: components point at the object files; items lift the objects by h/2
    model = ET.fromstring(z.read("3D/3dmodel.model"))
    assert model.find(f"{CORE}metadata[@name='Title']").text == "Test & tags"
    items = model.findall(f"{CORE}build/{CORE}item")
    assert [float(i.get("transform").split()[-1]) for i in items] == [pytest.approx(2.1), pytest.approx(2.5)]
    paths = {c.get(f"{PROD}path") for c in model.iter(f"{CORE}component")}
    assert paths == {"/3D/Objects/object_1.model", "/3D/Objects/object_2.model"}
    rels = ET.fromstring(z.read("3D/_rels/3dmodel.model.rels"))
    assert {r.get("Target") for r in rels} == paths

    # object meshes are centred on z = 0 (and in x, y), parts keep their relative placement
    obj = ET.fromstring(z.read("3D/Objects/object_1.model"))
    zs = [float(v.get("z")) for v in obj.iter(f"{CORE}vertex")]
    xs = [float(v.get("x")) for v in obj.iter(f"{CORE}vertex")]
    assert (min(zs), max(zs)) == (pytest.approx(-2.1), pytest.approx(2.1))
    assert (min(xs), max(xs)) == (pytest.approx(-20), pytest.approx(20))
    assert len(obj.findall(f"{CORE}resources/{CORE}object")) == 2

    # per-part extruders
    ms = ET.fromstring(z.read("Metadata/model_settings.config"))
    parts = {p.find("metadata[@key='name']").get("value"): p.find("metadata[@key='extruder']").get("value")
             for p in ms.iter("part")}
    assert parts == {"base": "4", "letters": "1", "Spare": "2"}
    assert len(ms.findall("plate/model_instance")) == 2 and len(ms.findall("assemble/assemble_item")) == 2

    # settings: per-extruder keys stay lists, the overrides are declared, the purge is scaled
    ps = json.loads(z.read("Metadata/project_settings.config"))
    assert ps == cfg
    assert ps["wall_loops"] == "4" and isinstance(ps["outer_wall_speed"], list)
    assert set(ps["outer_wall_speed"]) == {"60"}
    n = len(ps["filament_colour"])
    assert ps["different_settings_to_system"] == ["brim_type;outer_wall_speed;wall_loops"] + [""] * (n + 1)
    assert float(ps["flush_volumes_matrix"][3 * n + 0]) == round(base_flush * 1.5)


@pytest.mark.parametrize("change, msg", [
    (lambda p: p.process.update(not_a_setting="1"), "unknown Creality setting"),
    (lambda p: setattr(p.objects[0].parts[0], "extruder", 9), "extruder 9 does not exist"),
    (lambda p: setattr(p.objects[0], "position", (250.0, 130.0)), "does not fit"),
    (lambda p: setattr(p.objects[0], "position", (110.0, 215.0)), "prime tower"),
    (lambda p: p.objects.clear(), "at least one object"),
])
def test_project_errors(tmp_path, change, msg):
    p = two_colour_project()
    change(p)
    with pytest.raises(c3.ProjectError, match=msg):
        c3.write_project(tmp_path / "x.3mf", p)


def test_slots_and_material_checks():
    cfg = c3.load_template()
    assert [s["type"] for s in c3.slots(cfg)] == ["PLA", "PLA", "PETG", "PLA"]
    assert c3.slot_for(cfg, "petg") == 3
    assert c3.slot_for(cfg, "PLA", "#6c84ff") == 4
    c3.check_material(cfg, 3, "PETG")
    with pytest.raises(c3.ProjectError, match="holds PLA, not PETG"):
        c3.check_material(cfg, 1, "PETG")
    with pytest.raises(c3.ProjectError, match="no slot holds ABS"):
        c3.slot_for(cfg, "ABS")


def test_cli_print_project(tmp_path, capsys):
    write_ascii_stl(tmp_path / "base.stl", box(40, 15, 3))
    write_ascii_stl(tmp_path / "top.stl", box(30, 8, 1, z0=3))
    write_ascii_stl(tmp_path / "solo.stl", box(10, 10, 10))
    out = tmp_path / "proj.3mf"
    assert main(["print", "project", str(out), f"Tag={tmp_path / 'base.stl'}@4+{tmp_path / 'top.stl'}@1",
                 str(tmp_path / "solo.stl"), "--set", "wall_loops=3"]) == 0
    assert "2 object(s), 3 part(s)" in capsys.readouterr().out
    ms = zipfile.ZipFile(out).read("Metadata/model_settings.config").decode()
    assert 'value="Tag"' in ms and 'value="solo"' in ms
    assert main(["print", "project", str(out), str(tmp_path / "solo.stl"), "--set", "nope=1"]) == 1
    assert main(["print", "slots"]) == 0
    assert "slot 3: PETG" in capsys.readouterr().out


def test_settings_are_changed_on_a_copy_and_everything_else_is_kept(tmp_path, capsys):
    src = tmp_path / "tag.3mf"
    c3.write_project(src, two_colour_project(), today="2026-12-09")
    out = tmp_path / "ai" / "tag.3mf"
    with pytest.raises(c3.ProjectError, match="new file"):
        c3.patch_settings(src, src, {"wall_loops": "3"})
    with pytest.raises(c3.ProjectError, match="unknown Creality setting 'walls'"):
        c3.patch_settings(src, out, {"walls": "3"})
    assert main(["print", "settings", str(src), "--set", "wall_loops=6", "--set", "sparse_infill_density=25%",
                 "--out", str(out), "--result", str(tmp_path / "result.json")]) == 0
    res = json.loads((tmp_path / "result.json").read_text())
    assert res["changed"]["wall_loops"][1] in ("6", ["6"]) and res["ok"]
    cfg = c3.project_settings(out)
    assert cfg["wall_loops"] in ("6", ["6"]) and cfg["sparse_infill_density"] in ("25%", ["25%"])
    assert {"sparse_infill_density", "wall_loops"} <= set(cfg["different_settings_to_system"][0].split(";"))
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out) as b:
        assert a.namelist() == b.namelist()
        assert all(a.read(n) == b.read(n) for n in a.namelist() if n != c3.SETTINGS)
    assert c3.project_settings(src)["wall_loops"] != cfg["wall_loops"]           # the original is untouched
    capsys.readouterr()
    assert main(["print", "settings", str(out), "--get", "wall_loops"]) == 0
    assert '"wall_loops"' in capsys.readouterr().out


def test_settings_can_replace_the_project_when_asked(tmp_path):
    src = tmp_path / "tag.3mf"
    c3.write_project(src, two_colour_project(), today="2026-12-09")
    assert main(["print", "settings", str(src), "--set", "wall_loops=6", "--out", str(src), "--replace"]) == 0
    assert c3.project_settings(src)["wall_loops"] in ("6", ["6"])
    assert not (tmp_path / "tag.3mf.part").exists()


def test_cli_copies_wrap_into_rows(tmp_path, capsys):
    """20 pins (24 x 18 mm) don't fit in one row of a 260 mm bed: they wrap into rows, all on the bed, clear of the tower."""
    write_ascii_stl(tmp_path / "pin.stl", box(24, 18, 3))
    out = tmp_path / "pins.3mf"
    assert main(["print", "project", str(out), f"Pin={tmp_path / 'pin.stl'}@1", "--copies", "20"]) == 0
    assert "20 object(s), 20 part(s)" in capsys.readouterr().out
    cfg = c3.load_template()
    objs = [c3.PrintObject(f"Pin {i}", [c3.Part(read_stl(tmp_path / "pin.stl"), 1)]) for i in range(20)]
    pts = c3._place(objs, cfg)
    assert len({round(y) for _, y in pts}) > 1                       # more than one row
    for x, y in pts:
        assert 12 <= x <= 248 and 9 <= y <= 251
    for i, (x1, y1) in enumerate(pts):                               # no overlaps
        for x2, y2 in pts[i + 1:]:
            assert abs(x1 - x2) >= 24 or abs(y1 - y2) >= 18


def test_copies_that_cannot_fit_say_how_many_do(tmp_path):
    write_ascii_stl(tmp_path / "big.stl", box(60, 60, 3))
    objs = [c3.PrintObject(f"B{i}", [c3.Part(read_stl(tmp_path / "big.stl"), 1)]) for i in range(30)]
    with pytest.raises(c3.ProjectError, match=r"fit on one plate, use fewer copies"):
        c3._place(objs, c3.load_template())


def test_cli_flat_lays_an_upright_part_down(tmp_path, capsys):
    """A 24 x 3 x 18 mm pin exported standing up is laid on its face: 3 mm tall."""
    write_ascii_stl(tmp_path / "pin.stl", box(24, 3, 18))
    out = tmp_path / "pins.3mf"
    assert main(["print", "project", str(out), f"{tmp_path / 'pin.stl'}@1", "--flat", "--copies", "2"]) == 0
    from cad_egd.printprep.stl import Mesh
    with zipfile.ZipFile(out) as z:
        objs = [n for n in z.namelist() if n.startswith("3D/Objects/")]
        root = ET.fromstring(z.read(objs[0]))
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    zs = [float(v.get("z")) for v in root.iterfind(".//m:vertex", ns)]
    ys = [float(v.get("y")) for v in root.iterfind(".//m:vertex", ns)]
    assert round(max(zs) - min(zs), 3) == 3.0 and round(max(ys) - min(ys), 3) == 18.0
    assert Mesh is not None
