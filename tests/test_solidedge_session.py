"""The background Solid Edge session against a fake application: STL always ends up in millimetres
(Solid Edge's own unit option is left alone), the log says so, STEP is moved into place, the
instance is always quit, and inspect reports features and named dimensions."""

from pathlib import Path

import pytest

from cad_egd.adapters.solidedge import session
from cad_egd.core.adapter import CadError
from cad_egd.printprep.stl import box, read_stl


class Var:
    def __init__(self, name, value, units=1):
        self.Name = self.DisplayName = name
        self.Value, self.UnitsType = value, units


class Coll:
    def __init__(self, items):
        self.items = items
        self.Count = len(items)

    def Item(self, i):
        return self.items[i - 1]


class Doc:
    def __init__(self, path, unit):
        self.path, self.unit, self.closed = path, unit, False
        self.DesignEdgebarFeatures = Coll([type("F", (), {"Name": "ExtrudedProtrusion_1", "Suppress": False})()])
        self.Variables = type("V", (), {"Query": lambda s, *a: Coll([Var("Linear_1", 0.025), Var("Angular_1", 1.5707963, 10)])})()
        body = type("B", (), {"GetRange": lambda s: ((0, 0, 0), (0.025, 0.00935, 0.0398))})()
        self.Models = Coll([type("M", (), {"Body": body})()])

    def SaveAs(self, out):
        out = Path(out)
        if out.suffix == ".stl":
            m = box(1, 0.5, 0.25)                                          # 1 x 0.5 x 0.25 in
            session.write_binary_stl(out, m, header="Solid Edge")
            out.with_suffix(".log").write_text(f"Solid Edge Translation to STL\nExport Units:{self.unit}\n")
        else:
            out.write_text("ISO-10303-21;")

    def Close(self, save):
        self.closed = True


class App:
    def __init__(self, unit="Inch"):
        self.unit, self.quit, self.docs = unit, False, []
        app = self

        class Docs:
            def Open(self, p):
                d = Doc(p, app.unit)
                app.docs.append(d)
                return d
        self.Documents = Docs()

    def Quit(self):
        self.quit = True


@pytest.fixture
def fake(monkeypatch):
    apps = []

    def factory(unit="Inch"):
        a = App(unit)
        apps.append(a)
        return a
    monkeypatch.setattr(session, "app_factory", factory)
    return apps


def test_export_is_always_millimetres_and_the_log_says_so(tmp_path, fake):
    part = tmp_path / "stand.par"
    part.write_bytes(b"x")
    res = session.export(part, tmp_path / "out" / "stand.stl", tmp_path / "out" / "stand.step")
    lo, hi = read_stl(tmp_path / "out" / "stand.stl").bounds()
    assert [round(hi[i] - lo[i], 3) for i in range(3)] == [25.4, 12.7, 6.35]
    assert res["converted_from_mm_per_unit"] == 25.4
    assert "Export Units:Millimeter" in (tmp_path / "out" / "stand.log").read_text()
    assert (tmp_path / "out" / "stand.step").read_text() == "ISO-10303-21;"
    assert fake[0].quit and fake[0].docs[0].closed


def test_a_missing_part_or_nothing_to_export(tmp_path, fake):
    with pytest.raises(CadError):
        session.export(tmp_path / "none.par", tmp_path / "x.stl")
    (tmp_path / "p.par").write_bytes(b"x")
    with pytest.raises(CadError):
        session.export(tmp_path / "p.par")


def test_inspect_lists_features_and_dimensions(tmp_path, fake):
    (tmp_path / "p.par").write_bytes(b"x")
    out = session.inspect(tmp_path / "p.par")
    assert out["features"] == [{"name": "ExtrudedProtrusion_1", "suppressed": False}]
    assert out["variables"] == [{"name": "Linear_1", "value": 25.0, "unit": "mm"},
                                {"name": "Angular_1", "value": 90.0, "unit": "deg"}]
    assert fake[0].quit


class View:
    def __init__(self, w, h, x, y, scale=1.0):
        self.w, self.h, self.x, self.y, self.ScaleFactor = w, h, x, y, scale

    def Range(self):
        s = self.ScaleFactor
        return (self.x, self.y, self.x + self.w * s + 0.0127, self.y + self.h * s + 0.0127)

    def GetOrigin(self):
        return self.x, self.y

    def SetOrigin(self, x, y):
        self.x, self.y = x, y


class Draft:
    def __init__(self, app, path=None):
        self.app, self.path, self.saved, self.updated, self.text = app, path, [], False, None
        part = self
        self.views = []

        class Views:
            def AddPartView(self, link, orient, scale, x, y, kind):
                v = View(*({4: (0.025, 0.0398), 9: (0.035, 0.045)}[orient]), x, y, scale)
                part.views.append(v)
                return v

            def AddByFold(self, src, fold, x, y):
                v = View(*({1: (0.025, 0.00935), 3: (0.00935, 0.0398)}[fold]), x, y, src.ScaleFactor)
                part.views.append(v)
                return v

        class Boxes:
            def Add(self, x, y, z):
                box = type("T", (), {})()
                part.box = box
                return box

        sheet = type("S", (), {})()
        sheet.SheetSetup = type("SS", (), {"SheetWidth": 0.594, "SheetHeight": 0.42})()
        sheet.DrawingViews, sheet.TextBoxes = Views(), Boxes()
        self.ActiveSheet = sheet
        self.ModelLinks = type("ML", (), {"Add": lambda s, p: ("link", p)})()
        self.SummaryInfo = type("SI", (), {})()

    def UpdateAll(self, force):
        self.updated = True

    def SaveAs(self, out):
        Path(out).write_text("pdf" if str(out).endswith(".pdf") else "dft")
        self.saved.append(Path(out).suffix)

    def Close(self, save):
        pass


@pytest.fixture
def draft_app(monkeypatch, tmp_path):
    made = []

    def factory():
        a = App()
        a.drafts = []

        class Docs:
            def Open(self, p):
                if str(p).endswith(".dft"):
                    d = Draft(a, p)
                    a.drafts.append(d)
                    return d
                return Doc(p, "Inch")

            def Add(self, progid, template):
                d = Draft(a)
                a.drafts.append(d)
                return d
        a.Documents = Docs()
        made.append(a)
        return a
    tpl = tmp_path / "iso metric draft.dft"
    tpl.write_text("template")
    monkeypatch.setattr(session, "app_factory", factory)
    monkeypatch.setattr(session, "default_template", lambda: tpl)
    return made


def test_a_drawing_is_made_to_fit_then_updated(tmp_path, draft_app):
    part = tmp_path / "stand.par"
    part.write_bytes(b"x")
    res = session.drawing(part, tmp_path / "stand.dft", tmp_path / "stand-drawing.pdf")
    assert (res["action"], res["scale"]) == ("made", "4:1")
    d = [x for a in draft_app for x in a.drafts][0]
    assert all(v.ScaleFactor == 4 for v in d.views)
    assert all(v.Range()[2] <= 0.594 * 0.78 + 1e-9 and v.Range()[3] <= 0.42 * 0.82 + 1e-9 for v in d.views)
    assert "SCALE 4:1" in d.box.Text and "MODEL DIMENSIONS: Linear_1 = 25 mm" in d.box.Text
    assert d.SummaryInfo.Title == "stand"
    assert (tmp_path / "stand.dft").read_text() == "dft" and (tmp_path / "stand-drawing.pdf").read_text() == "pdf"
    res = session.drawing(part, tmp_path / "stand.dft")
    assert res["action"] == "updated"
    assert [x for a in draft_app for x in a.drafts][-1].updated
    assert all(a.quit for a in draft_app)


class EditDoc(Doc):
    """A part whose Linear_1 drives its width; Linear_2 is held by the part's rules; cuts do nothing."""

    def __init__(self, path, unit):
        super().__init__(path, unit)
        self.vars = [Var("Linear_1", 0.025), Var("Linear_2", 0.040)]
        doc = self

        class Held(Var):
            def __setattr__(self, k, v):
                if k == "Value" and getattr(self, "Value", None) is not None:
                    return                                    # Solid Edge keeps it
                super().__setattr__(k, v)
        self.vars[1] = Held("Linear_2", 0.040)
        self.Variables = type("V", (), {"Query": lambda s, *a: Coll(doc.vars)})()

        class Body:
            Volume = 4.6e-6

            def GetRange(self):
                return (0, 0, 0), (doc.vars[0].Value, 0.00935, 0.0398)
        self.Models = Coll([type("M", (), {"Body": Body()})()])
        self.saved = False

    def Save(self):
        self.saved = True


def test_edits_go_to_a_new_file_and_each_op_says_whether_it_took(tmp_path, monkeypatch, fake):
    part = tmp_path / "stand.par"
    part.write_bytes(b"original")
    monkeypatch.setattr(Doc, "__new__", lambda cls, *a: object.__new__(EditDoc))
    monkeypatch.setattr(session, "_extrude", lambda doc, op: (_ for _ in ()).throw(CadError("it didn't remove any material")))
    with pytest.raises(CadError, match="new file"):
        session.edit(part, [], part)
    res = session.edit(part, [
        {"op": "set_dimension", "name": "Linear_1", "value": 30},
        {"op": "set_dimension", "name": "Linear_2", "value": 50},
        {"op": "set_dimension", "name": "Linear_9", "value": 5},
        {"op": "hole", "plane": "front", "x": 5, "y": 5, "diameter": 3},
        {"op": "spin", "feature": "x"},
    ], tmp_path / "ai" / "stand.par")
    ok = [(o["ok"], o.get("result") or o.get("error")) for o in res["ops"]]
    assert ok[0] == (True, "Linear_1 = 30")
    assert not ok[1][0] and "kept Linear_2 at 40" in ok[1][1]
    assert not ok[2][0] and "the part has Linear_1, Linear_2" in ok[2][1]
    assert not ok[3][0] and "didn't remove" in ok[3][1]
    assert not ok[4][0] and "unknown op 'spin'" in ok[4][1]
    assert res["ok"] is False
    assert (res["before"]["size_mm"][0], res["after"]["size_mm"][0]) == (25.0, 30.0)
    assert res["dimensions"] == {"Linear_1": 30.0, "Linear_2": 40.0}
    assert part.read_bytes() == b"original" and (tmp_path / "ai" / "stand.par").is_file()
    assert all(a.quit for a in fake)


def test_ops_file_needs_the_schema(tmp_path):
    f = tmp_path / "ops.json"
    f.write_text('{"ops": []}')
    with pytest.raises(CadError, match="se-edit@1"):
        session.load_ops(f)
    f.write_text('{"schema": "cad-egd/se-edit@1", "ops": [{"op": "delete", "feature": "Cut_1"}]}')
    assert session.load_ops(f) == [{"op": "delete", "feature": "Cut_1"}]


def test_scale_text_is_read_both_ways():
    assert session.parse_scale("2:1") == 2 and session.parse_scale("1:2") == 0.5 and session.parse_scale(1.5) == 1.5
    assert session.parse_scale("") is None
    with pytest.raises(CadError, match="scale must look like"):
        session.parse_scale("big")


# ---- opening: Documents.Open can hand back a stub

class Real:
    """A loaded part: its model is there."""

    def __init__(self, path):
        self.FullName = str(path)
        self.Models = Coll([object()])


class Stub:
    """What Documents.Open sometimes returns: an object without the document's members."""
    FullName = ""
    closed = False

    def Close(self, save):
        self.closed = True


def test_open_takes_the_real_document_from_the_list_when_open_returns_a_stub(tmp_path, monkeypatch):
    monkeypatch.setattr(session.time, "sleep", lambda s: None)
    part = tmp_path / "stand.par"
    part.write_bytes(b"x")
    real = Real(part)

    class Docs:
        listed: list = []

        def Open(self, p):
            Docs.listed = [real]                    # listed a moment after Open returns
            return Stub()

        @property
        def Count(self):
            return len(Docs.listed)

        def Item(self, i):
            return Docs.listed[i - 1]
    app = type("A", (), {"Documents": Docs()})()
    assert session.open_doc(app, part) is real


def test_open_retries_a_stub_and_gives_up_with_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(session.time, "sleep", lambda s: None)
    part = tmp_path / "stand.par"
    part.write_bytes(b"x")
    stubs = []

    class Docs:
        def Open(self, p):
            stubs.append(Stub())
            return stubs[-1]
    app = type("A", (), {"Documents": Docs()})()
    with pytest.raises(CadError, match="came back empty"):
        session.open_doc(app, part)
    assert len(stubs) == 4 and all(s.closed for s in stubs)    # each stub closed before trying again
    calls = []

    class Flaky:
        def Open(self, p):
            calls.append(p)
            if len(calls) == 1:
                raise RuntimeError("first Open after a start")
            return Real(p)
    app = type("A", (), {"Documents": Flaky()})()
    assert isinstance(session.open_doc(app, part), Real) and len(calls) == 2


# ---- shape ops: outlines, patterns and mirror copies (no Solid Edge needed)

def test_patterns_and_mirror_copies_of_a_shape():
    copies = session._copies({"op": "hole", "plane": "top", "x": 10, "y": 5, "diameter": 4,
                              "pattern": {"type": "linear", "count": 2, "dx": 5}, "mirror": "x"})
    assert [c for _, c in copies] == [(10, 5), (15, 5), (-10, 5), (-15, 5)]
    on_line = session._copies({"op": "cut_slot", "plane": "top", "x": 0, "y": 5, "length": 10, "width": 3, "mirror": "x"})
    assert len(on_line) == 1                                     # a slot on the mirror line is its own image
    turned = session._copies({"op": "cut_rect", "plane": "top", "x": 10, "y": 0, "width": 4, "height": 2,
                              "pattern": {"type": "circle", "count": 4}})
    assert [(round(x, 6), round(y, 6)) for _, (x, y) in turned] == [(10, 0), (0, 10), (-10, 0), (0, -10)]
    path = session._copies({"op": "cut_profile", "plane": "front", "path": [[0, 0], [4, 0], {"via": [2, 3], "to": [0, 0]}]})
    assert path[0][1] == pytest.approx((2, 1.5))
    with pytest.raises(CadError, match="at least its width"):
        session._copies({"op": "pad_slot", "plane": "top", "x": 0, "y": 0, "length": 2, "width": 3})
    with pytest.raises(CadError, match="mirror is x"):
        session._copies({"op": "hole", "plane": "top", "x": 0, "y": 0, "diameter": 3, "mirror": "z"})
    with pytest.raises(CadError, match="needs diameter"):
        session._copies({"op": "hole", "plane": "top", "x": 0, "y": 0})


class MirroredDoc:
    """A part that already holds a body mirror."""

    def __init__(self):
        mp = Coll([type("MP", (), {"Name": "MirrorBody_1"})()])
        self.Models = Coll([type("M", (), {"MirrorParts": mp})()])


def test_nothing_is_added_after_a_body_mirror():
    for op in ({"op": "hole", "plane": "top", "x": 0, "y": 0, "diameter": 3},
               {"op": "fillet", "edges": "top", "radius": 1}, {"op": "mirror", "plane": "right"}):
        with pytest.raises(CadError, match=r"body mirror \(MirrorBody_1\).*put mirror last"):
            session._apply(MirroredDoc(), op, {})
    plain = type("D", (), {"Models": Coll([type("M", (), {})()])})()
    with pytest.raises(CadError, match="MirrorBody_3"):
        session._apply(plain, {"op": "pad_circle", "plane": "top", "x": 0, "y": 0, "diameter": 3, "depth": 2},
                       {"mirrored": "MirrorBody_3"})


def test_op_checks_before_solid_edge_is_asked(tmp_path):
    doc = type("D", (), {"Models": Coll([type("M", (), {})()])})()
    with pytest.raises(CadError, match="plain file name ending in .par"):
        session._apply(doc, {"op": "save_mirrored", "plane": "right", "file": "../x.par"},
                       {"tmp": tmp_path, "out_dir": tmp_path, "pending": []})
    (tmp_path / "left.par").write_bytes(b"x")
    with pytest.raises(CadError, match="already exists"):
        session._apply(doc, {"op": "save_mirrored", "plane": "right", "file": "left.par"},
                       {"tmp": tmp_path, "out_dir": tmp_path, "pending": []})
    with pytest.raises(CadError, match="only works inside an edit run"):
        session._apply(doc, {"op": "save_mirrored", "plane": "right", "file": "y.par"})
    with pytest.raises(CadError, match="plane must be one of"):
        session._apply(doc, {"op": "mirror", "plane": "diagonal"})
    with pytest.raises(CadError, match="keep_original is true"):
        session._apply(doc, {"op": "mirror", "plane": "right", "keep_original": "yes"})
    with pytest.raises(CadError, match="countersink|revolve_cut") as e:
        session._apply(doc, {"op": "drill"})
    assert "revolve_cut" in str(e.value) and "save_mirrored" in str(e.value)
