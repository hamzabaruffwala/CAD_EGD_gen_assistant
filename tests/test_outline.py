"""Sketch geometry shared by the Solid Edge edits and the part spec: paths with arcs, slots, rectangles, patterns,
mirror images and picking edges by where they are. Plain Python, no CAD software."""

import math

import pytest

from cad_egd.core import outline as O


def test_a_path_closes_itself_and_arcs_bulge_the_right_way():
    segs = O.parse_path([[0, 28], [-6, 8], {"via": [0, -10], "to": [6, 8]}])
    assert [s[0] for s in segs] == ["line", "arc", "line"]
    assert segs[-1] == ("line", (6.0, 8.0), (0.0, 28.0))          # closed back to the start
    (x0, y0), (x1, y1) = O.bbox(segs)
    assert (x0, x1, y1) == (pytest.approx(-10), pytest.approx(10), 28) and y0 == pytest.approx(-10)
    assert abs(O.area(segs)) > 300


def test_arc_bounding_box_includes_only_the_quadrants_it_passes():
    half = [("arc", (10, 0), (0, 10), (-10, 0))]                    # upper half circle, r = 10
    (a, b) = O.bbox(half)
    assert [*a, *b] == pytest.approx([-10, 0, 10, 10], abs=1e-9)
    lower = [("arc", (10, 0), (0, -10), (-10, 0))]
    (a, b) = O.bbox(lower)
    assert [*a, *b] == pytest.approx([-10, -10, 10, 0], abs=1e-9)
    centre, r = O.circle_through((10, 0), (0, 10), (-10, 0))
    assert centre == (pytest.approx(0), pytest.approx(0)) and r == pytest.approx(10)


@pytest.mark.parametrize("path, msg", [
    ([[0, 0]], "at least 2"),
    ([{"via": [0, 1], "to": [1, 1]}, [0, 0]], "must start with a point"),
    ([[0, 0], [0, 0], [1, 1]], "same point twice"),
    ([[0, 0], {"via": [1, 1], "to": [2, 2]}], "in a line"),
    ([[0, 0], [5, 0]], "no area"),
    ([[0, 0], [5, 0], [10, 0]], "no area"),
    ([[0, 0], {"via": [1]}], "an arc is"),
    ([[0, "a"], [1, 1], [2, 0]], "must be numbers"),
])
def test_bad_paths_are_refused(path, msg):
    with pytest.raises(O.OutlineError, match=msg):
        O.parse_path(path)


def test_slots_and_turned_rectangles():
    s = O.slot(0, 0, 16, 5)
    assert O.bbox(s) == ((pytest.approx(-8), pytest.approx(-2.5)), (pytest.approx(8), pytest.approx(2.5)))
    assert abs(O.area(s)) == pytest.approx(11 * 5 + math.pi * 2.5 ** 2, rel=2e-3)
    v = O.slot(0, 0, 16, 5, angle=90)
    assert O.bbox(v)[1] == (pytest.approx(2.5), pytest.approx(8))
    assert O.slot(1, 2, 4, 4) == [("circle", (1, 2), 2.0)]            # as long as it is wide: a circle
    with pytest.raises(O.OutlineError, match="at least its width"):
        O.slot(0, 0, 3, 5)
    r = O.rect(0, 0, 10, 2, angle=90)
    assert O.bbox(r) == ((pytest.approx(-1), pytest.approx(-5)), (pytest.approx(1), pytest.approx(5)))


def test_patterns_start_with_the_shape_itself():
    assert O.pattern_moves(None, (3, 4)) == [(0.0, 0.0, 0.0, (3, 4))]
    lin = O.pattern_moves({"type": "linear", "count": 3, "dx": 5}, (0, 0))
    assert [(m[0], m[1]) for m in lin] == [(0, 0), (5, 0), (10, 0)]
    grid = O.pattern_moves({"type": "grid", "count_x": 2, "count_y": 2, "dx": 4, "dy": 6}, (0, 0))
    assert sorted((m[0], m[1]) for m in grid) == [(0, 0), (0, 6), (4, 0), (4, 6)]
    circ = O.pattern_moves({"type": "circle", "count": 4, "center": [0, 0]}, (10, 0))
    ends = [(round(10 + m[0], 6), round(m[1], 6), m[2]) for m in circ]
    assert ends == [(10, 0, 0), (0, 10, 90), (-10, 0, 180), (0, -10, 270)]
    upright = O.pattern_moves({"type": "circle", "count": 2, "rotate": False}, (10, 0))
    assert [m[2] for m in upright] == [0, 0]
    arc = O.pattern_moves({"type": "circle", "count": 3, "angle": 90}, (10, 0))
    assert [m[2] for m in arc] == [0, 45, 90]                         # spread over a part turn, both ends included


@pytest.mark.parametrize("pat, msg", [
    ({"type": "spiral"}, "type must be"),
    ({"type": "linear", "count": 3}, "give dx"),
    ({"type": "linear", "count": 0, "dx": 1}, "1..500"),
    ({"type": "grid", "count_x": 2, "count_y": 1}, "give dx"),
    ({"type": "circle", "count": 3, "angle": 0}, "not 0"),
    ({"type": "circle", "count": 3, "rotate": "yes"}, "true or false"),
    ({"type": "linear", "count": 2, "dx": 1, "spacing": 3}, "unknown keys"),
])
def test_bad_patterns_are_refused(pat, msg):
    with pytest.raises(O.OutlineError, match=msg):
        O.pattern_moves(pat, (0, 0))


def test_transform_and_mirror_images():
    sq = O.rect(5, 0, 2, 2)
    turned = O.transform(sq, rot=90, about=(0, 0))
    assert O.bbox(turned) == ((pytest.approx(-1), pytest.approx(4)), (pytest.approx(1), pytest.approx(6)))
    m = O.reflect(O.slot(10, 3, 8, 2, angle=30), "x")
    assert O.bbox(m)[0][0] == pytest.approx(-O.bbox(O.slot(10, 3, 8, 2, angle=30))[1][0])
    assert O.same_outline(O.reflect(O.circle(0, 5, 3), "x"), O.circle(0, 5, 3))     # on the line: its own image
    assert not O.same_outline(O.reflect(O.circle(4, 5, 3), "x"), O.circle(4, 5, 3))
    assert O.mirror_axes("xy") == ["x", "y"] and O.mirror_axes(None) == []
    with pytest.raises(O.OutlineError):
        O.mirror_axes("z")


BOX = ((-20, -15, 0), (20, 15, 8))
EDGES = [((-20, -15, 8), (20, -15, 8)),       # 0 top, along X
         ((20, -15, 8), (20, 15, 8)),         # 1 top, along Y
         ((-20, -15, 0), (20, -15, 0)),       # 2 bottom, along X
         ((20, 15, 0), (20, 15, 8)),          # 3 vertical
         ((3, 3, 8), (7, 7, 8))]              # 4 a hole's top circle


def test_edges_are_picked_by_where_they_are():
    assert O.select_edges(EDGES, "top", BOX) == [0, 1, 4]
    assert O.select_edges(EDGES, {"where": "top"}, BOX, ["line", "line", "line", "line", "curve"]) == [0, 1, 4]
    assert O.select_edges(EDGES, {"where": "top", "kind": "line"}, BOX, ["line"] * 4 + ["curve"]) == [0, 1]
    assert O.select_edges(EDGES, {"where": "bottom"}, BOX) == [2]
    assert O.select_edges(EDGES, {"where": "vertical"}, BOX) == [3]
    assert O.select_edges(EDGES, {"axis": "x"}, BOX) == [0, 2]
    assert O.select_edges(EDGES, {"at": {"z": 8}}, BOX) == [0, 1, 4]
    assert O.select_edges(EDGES, {"near": [20, 15, 7.5]}, BOX) == [1, 3]
    assert O.select_edges(EDGES, {"within": [[0, 0, 7], [10, 10, 9]]}, BOX) == [4]
    with pytest.raises(O.OutlineError, match="isn't available"):
        O.select_edges(EDGES, {"kind": "line"}, BOX)


@pytest.mark.parametrize("sel, msg", [
    ({}, "give a selector"),
    ({"where": "sides"}, "where must be"),
    ({"axis": "w"}, "axis must be"),
    ({"at": {"z": 1, "x": 2}}, "one plane"),
    ({"near": [1, 2]}, "near is"),
    ({"within": [[0, 0, 0]]}, "within is"),
    ({"kind": "arc"}, "kind must be"),
    ({"colour": "red"}, "unknown keys"),
    ({"near": [1, 2, "x"]}, "numbers"),
])
def test_bad_edge_selectors_are_refused(sel, msg):
    with pytest.raises(O.OutlineError, match=msg):
        O.check_selector(sel)
