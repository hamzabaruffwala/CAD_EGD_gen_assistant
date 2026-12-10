"""Drawing layout, the SVG/PDF writer and the spec-vs-solid comparison, all without FreeCAD."""

import re
import xml.etree.ElementTree as ET

import pytest

from cad_egd.core.partspec import load_spec
from cad_egd.drawing.sheet import HIDDEN, Canvas, text_width
from cad_egd.drawing.techdraw_part import _measured_rows, describe, make_sheet
from cad_egd.partgen.freecad_build import compare, stem_for
from conftest import PLATE, SPACER


def box_views(w, d, h):
    """Fake projected views of a w x d x h box (what the worker's project op returns)."""
    def rect(x0, y0, x1, y1):
        return {"visible": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]], "hidden": [], "smooth": [],
                "bbox": [[x0, y0], [x1, y1]]}
    return {"front": rect(-w / 2, 0, w / 2, h), "plan": rect(-w / 2, -d / 2, w / 2, d / 2),
            "end": rect(-d / 2, 0, d / 2, h), "iso": rect(-60, -40, 60, 45)}


def svg_text(svg: str) -> str:
    root = ET.fromstring(svg)
    return " | ".join("".join(t.itertext()) for t in root.iter("{http://www.w3.org/2000/svg}text"))


def test_plate_sheet_content():
    spec = load_spec(PLATE)
    c = make_sheet(box_views(90, 124, 6), spec, date="2026-12-09")
    text = svg_text(c.to_svg())
    for want in ("Reader adapter plate", "PETG (FDM)", "FIRST ANGLE", "AI DRAFT - NOT APPROVED", "2026-12-09",
                 "90*", "124*", "67", "74", "49*", "97*", "CONFIRM BEFORE PRINTING", "mech_dx = 49",
                 "B 4× Ø4.8 THRU, csk Ø9.2 × 90° (0.3 below face)", "PLAN", "FRONT", "END VIEW", "ISOMETRIC"):
        assert want in text, want
    assert (c.width, c.height) == (594, 420)  # report-a4 text sizes + this part: A2 at 1:1
    assert "1:1" in text


def test_concept_sheet_is_the_diagram_with_overall_sizes_and_nothing_else():
    spec = load_spec(PLATE)
    views = box_views(90, 124, 6)
    views["front"]["hidden"] = [[[-45, 1], [45, 1]]]
    full = make_sheet(views, spec, date="2026-12-09")
    c = make_sheet(views, spec, date="2026-12-09", concept=True)
    text = svg_text(c.to_svg())
    for want in ("Reader adapter plate", "PRELIMINARY CONCEPT FOR APPROVAL", "PETG", "2026-12-09", "90", "124",
                 "PLAN", "FRONT", "ISOMETRIC"):
        assert want in text, want
    for gone in ("CONFIRM", "NOTES", "FEATURES", "*", "AI DRAFT", "cad-egd", "THRU", "tolerance", "mech_dx"):
        assert gone not in text, gone
    assert len(text) < len(svg_text(full.to_svg())) / 2          # far less text than the engineering sheet
    assert (c.width, c.height) <= (full.width, full.height)      # and no taller strip to make room for it
    assert any(it.style == HIDDEN for it in full.items)
    assert not any(it.style == HIDDEN for it in c.items)         # no dashed hidden lines on the customer's sheet


def test_sheet_size_and_profile_options():
    spec = load_spec(SPACER)
    c = make_sheet(box_views(60, 60, 14), spec, profile="plain", sheet="A3")
    assert (c.width, c.height) == (420, 297)
    text = svg_text(c.to_svg())
    assert "14*" in text  # the boss height is assumed
    assert "on PCD 44, equally" in text


def test_measured_rows_keep_whole_bores_only():
    m = {"cylinders": [
        {"radius": 2, "x": 5, "y": 5, "vertical": True, "zmin": 0, "zmax": 6, "area": 2 * 3.1416 * 2 * 6},
        {"radius": 2, "x": -5, "y": 5, "vertical": True, "zmin": 0, "zmax": 6, "area": 2 * 3.1416 * 2 * 6},
        {"radius": 4, "x": 41, "y": 58, "vertical": True, "zmin": 0, "zmax": 6, "area": 0.25 * 2 * 3.1416 * 4 * 6},
    ]}
    rows = _measured_rows(m)
    assert len(rows) == 1 and rows[0].text.startswith("2× Ø4")


def test_describe_hole_variants():
    spec = load_spec(SPACER)
    texts = {f.id: describe(f) for f in spec.features}
    assert texts["bolts"].startswith("4× Ø4.5 THRU, c'bore Ø8.5 × 4.2 from bottom")
    assert texts["shaft-bore"] == "Ø12* THRU"


def test_pdf_is_well_formed():
    c = Canvas(100, 50, "t")
    c.rect(1, 1, 98, 48)
    c.circle(50, 25, 10)
    c.text(50, 25, "Ø4.8 × 90° (a)", 5, "middle")
    c.arrow((10, 10), (20, 10))
    pdf = c.to_pdf()
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    startxref = int(re.search(rb"startxref\n(\d+)", pdf).group(1))
    assert pdf[startxref:startxref + 4] == b"xref"
    offsets = [int(o) for o in re.findall(rb"(\d{10}) 00000 n", pdf)]
    for i, off in enumerate(offsets, start=1):
        assert pdf[off:].startswith(f"{i} 0 obj".encode())
    svg = c.to_svg()
    ET.fromstring(svg)
    assert "Ø4.8 × 90° (a)" in svg


def test_text_width_scales():
    assert text_width("MM", 10) == pytest.approx(2 * text_width("M", 10))
    assert text_width("A", 10, bold=True) > text_width("A", 10)


def fake_measure(spec, shift=(0, 0, 0), hole_error=0.0, solids=1):
    (lo, hi) = spec.expected_bbox()
    cyls = [{"radius": h["diameter"] / 2 + hole_error, "x": h["x"] + shift[0], "y": h["y"] + shift[1], "vertical": True,
             "zmin": 0, "zmax": 1 if h["thru"] else h["depth"]} for h in spec.expected_holes()]
    return {"bbox": [[lo[i] + shift[i] for i in range(3)], [hi[i] + shift[i] for i in range(3)]], "solids": solids,
            "valid": True, "volume": 1, "area": 1, "cylinders": cyls}


def test_compare_pass_shifted_and_fail():
    spec = load_spec(PLATE)
    res = compare(spec, fake_measure(spec, shift=(45, 62, 0)))
    assert res.passed, [i for i in res.items if not i.ok]
    assert len(res.items) == 1 + 3 + 8
    bad = compare(spec, fake_measure(spec, hole_error=0.2))
    assert not bad.passed and sum(not i.ok for i in bad.items) == 8
    assert not compare(spec, fake_measure(spec, solids=2)).passed
    assert res.as_dict()["measured"]["bbox_mm"][0] == [0.0, 0.0, 0.0]


def test_stem_for():
    assert stem_for(load_spec(PLATE)) == "reader-adapter-plate"
