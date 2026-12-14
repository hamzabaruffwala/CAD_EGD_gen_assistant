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
