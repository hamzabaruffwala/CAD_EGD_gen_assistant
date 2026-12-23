"""Plain-Python sketch geometry shared by the Solid Edge edits and the part spec: closed outlines made of lines
and arcs, slots, rotated rectangles, patterns of a shape, and picking a body's edges by where they are.

An outline is a list of segments in millimetres, in the sketch plane's own x/y:

* ``("line", (x0, y0), (x1, y1))``
* ``("arc", (x0, y0), (xm, ym), (x1, y1))`` - from the first point through the middle one to the last
* ``("circle", (cx, cy), r)`` - a whole circle (an outline of its own)

A *path* is how a person (or the AI) writes an outline: a list of points ``[x, y]``, where an item
``{"via": [x, y], "to": [x, y]}`` is an arc from the previous point through ``via`` to ``to``. The path is
closed back to its first point automatically (with a straight line, unless it already ends there).

Nothing here needs CAD software, so it is all tested on its own.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from typing import Any

Point = tuple[float, float]
Segment = tuple  # ("line", p0, p1) | ("arc", p0, pm, p1) | ("circle", c, r)

EPS = 1e-6


class OutlineError(ValueError):
    """The outline, pattern or edge selection is malformed."""


# ------------------------------------------------------------------------------------------ paths --
def _pt(raw: Any, where: str, num: Callable[[Any, str], float] | None = None) -> Point:
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise OutlineError(f"{where}: expected [x, y], got {raw!r}")
    if num is not None:
        return num(raw[0], f"{where}.x"), num(raw[1], f"{where}.y")
    try:
        return float(raw[0]), float(raw[1])
    except (TypeError, ValueError) as exc:
        raise OutlineError(f"{where}: [x, y] must be numbers, got {raw!r}") from exc


def parse_path(path: Any, where: str = "path", num: Callable[[Any, str], float] | None = None) -> list[Segment]:
    """A path (points and ``{via, to}`` arcs) as closed outline segments. ``num`` turns each coordinate into a
    number (the part spec passes its dim resolver here); by default coordinates must already be numbers."""
    if not isinstance(path, list) or len(path) < 2:
        raise OutlineError(f"{where}: expected a list of at least 2 items ([x, y] points or {{via, to}} arcs)")
    if isinstance(path[0], dict):
        raise OutlineError(f"{where}[0]: the path must start with a point [x, y]")
    start = cur = _pt(path[0], f"{where}[0]", num)
    segs: list[Segment] = []
    for i, item in enumerate(path[1:], start=1):
        w = f"{where}[{i}]"
        if isinstance(item, dict):
            unknown = set(item) - {"via", "to"}
            if unknown or "via" not in item or "to" not in item:
                raise OutlineError(f"{w}: an arc is {{via: [x, y], to: [x, y]}}")
            via, to = _pt(item["via"], f"{w}.via", num), _pt(item["to"], f"{w}.to", num)
            if _collinear(cur, via, to):
                raise OutlineError(f"{w}: the arc's three points are in a line (or two are the same)")
            segs.append(("arc", cur, via, to))
            cur = to
        else:
            to = _pt(item, w, num)
            if _dist(cur, to) < EPS:
                raise OutlineError(f"{w}: the same point twice in a row")
            segs.append(("line", cur, to))
            cur = to
    if _dist(cur, start) > EPS:
        segs.append(("line", cur, start))
    if len(segs) < 2 or (len(segs) == 2 and all(s[0] == "line" for s in segs)):
        raise OutlineError(f"{where}: the outline encloses no area")
    if abs(area(segs)) < EPS:
        raise OutlineError(f"{where}: the outline encloses no area")
    return segs


def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _collinear(a: Point, b: Point, c: Point) -> bool:
    return abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) < EPS or min(
        _dist(a, b), _dist(b, c), _dist(a, c)) < EPS


def circle_through(a: Point, b: Point, c: Point) -> tuple[Point, float]:
    """Centre and radius of the circle through three points."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < EPS:
        raise OutlineError("the arc's three points are in a line")
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return (ux, uy), math.hypot(ax - ux, ay - uy)


def _arc_angles(a: Point, m: Point, b: Point) -> tuple[Point, float, float, float]:
    """Centre, radius, start angle and signed sweep (radians) of the arc a -> m -> b."""
    (cx, cy), r = circle_through(a, m, b)
    t0 = math.atan2(a[1] - cy, a[0] - cx)
    tm = math.atan2(m[1] - cy, m[0] - cx)
    t1 = math.atan2(b[1] - cy, b[0] - cx)
    ccw = (t1 - t0) % (2 * math.pi)
    # counter-clockwise from a to b passes through m when m's angle lies inside that sweep
    sweep = ccw if (tm - t0) % (2 * math.pi) <= ccw else ccw - 2 * math.pi
    return (cx, cy), r, t0, sweep


def arc_centre(a: Point, m: Point, b: Point) -> Point:
    return circle_through(a, m, b)[0]


def sample(segs: Sequence[Segment], per_arc: int = 24) -> list[Point]:
    """Points along the outline (arcs broken into short chords): for areas and bounding boxes."""
    pts: list[Point] = []
    for s in segs:
        if s[0] == "line":
            pts += [s[1], s[2]]
        elif s[0] == "arc":
            (cx, cy), r, t0, sw = _arc_angles(s[1], s[2], s[3])
            pts += [(cx + r * math.cos(t0 + sw * k / per_arc), cy + r * math.sin(t0 + sw * k / per_arc))
                    for k in range(per_arc + 1)]
        else:
            (cx, cy), r = s[1], s[2]
            pts += [(cx + r * math.cos(2 * math.pi * k / per_arc), cy + r * math.sin(2 * math.pi * k / per_arc))
                    for k in range(per_arc)]
    return pts


def bbox(segs: Sequence[Segment]) -> tuple[Point, Point]:
    """Exact bounding box of an outline (arcs included at their extreme points)."""
    xs: list[float] = []
    ys: list[float] = []
    for s in segs:
        if s[0] == "line":
            xs += [s[1][0], s[2][0]]
            ys += [s[1][1], s[2][1]]
        elif s[0] == "circle":
            (cx, cy), r = s[1], s[2]
            xs += [cx - r, cx + r]
            ys += [cy - r, cy + r]
        else:
            (cx, cy), r, t0, sw = _arc_angles(s[1], s[2], s[3])
            xs += [s[1][0], s[3][0]]
            ys += [s[1][1], s[3][1]]
            for k in range(4):                           # the four quadrant points the arc passes
                t = k * math.pi / 2
                rel = (t - t0) % (2 * math.pi) if sw >= 0 else (t0 - t) % (2 * math.pi)
                if rel <= abs(sw) + EPS:
                    xs.append(cx + r * math.cos(t))
                    ys.append(cy + r * math.sin(t))
    if not xs:
        raise OutlineError("empty outline")
    return (min(xs), min(ys)), (max(xs), max(ys))


def area(segs: Sequence[Segment]) -> float:
    """Signed area (positive = counter-clockwise); a lone circle is its full area."""
    if len(segs) == 1 and segs[0][0] == "circle":
        return math.pi * segs[0][2] ** 2
    pts = sample(segs, 48)
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                     for i in range(len(pts)))


# ------------------------------------------------------------------------------------------ shapes --
def rect(x: float, y: float, w: float, h: float, angle: float = 0.0) -> list[Segment]:
    """A w x h rectangle centred on (x, y), turned `angle` degrees counter-clockwise."""
    if w <= 0 or h <= 0:
        raise OutlineError("width and height must be more than 0")
    pts = [_rot((x + dx, y + dy), (x, y), angle) for dx, dy in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2),
                                                                  (-w / 2, h / 2))]
    return [("line", pts[i], pts[(i + 1) % 4]) for i in range(4)]


def slot(x: float, y: float, length: float, width: float, angle: float = 0.0) -> list[Segment]:
    """A slot (stadium) centred on (x, y): `length` end to end, `width` across, turned `angle` degrees."""
    if width <= 0 or length <= 0:
        raise OutlineError("slot length and width must be more than 0")
    if length < width:
        raise OutlineError(f"slot length ({length:g}) must be at least its width ({width:g})")
    r, half = width / 2, (length - width) / 2
    if half < EPS:
        return [("circle", (x, y), r)]

    def p(dx: float, dy: float) -> Point:
        return _rot((x + dx, y + dy), (x, y), angle)
    return [("line", p(-half, -r), p(half, -r)), ("arc", p(half, -r), p(half + r, 0), p(half, r)),
            ("line", p(half, r), p(-half, r)), ("arc", p(-half, r), p(-half - r, 0), p(-half, -r))]


def circle(x: float, y: float, diameter: float) -> list[Segment]:
    if diameter <= 0:
        raise OutlineError("diameter must be more than 0")
    return [("circle", (x, y), diameter / 2)]


def _rot(p: Point, about: Point, deg: float) -> Point:
    if not deg:
        return p
    a = math.radians(deg)
    dx, dy = p[0] - about[0], p[1] - about[1]
    return about[0] + dx * math.cos(a) - dy * math.sin(a), about[1] + dx * math.sin(a) + dy * math.cos(a)


def transform(segs: Iterable[Segment], dx: float = 0.0, dy: float = 0.0, rot: float = 0.0,
              about: Point = (0.0, 0.0)) -> list[Segment]:
    """Turn the outline `rot` degrees about `about`, then move it by (dx, dy)."""
    def t(p: Point) -> Point:
        q = _rot(p, about, rot)
        return q[0] + dx, q[1] + dy
    out: list[Segment] = []
    for s in segs:
        if s[0] == "circle":
            out.append(("circle", t(s[1]), s[2]))
        else:
            out.append((s[0], *[t(p) for p in s[1:]]))
    return out


def reflect(segs: Iterable[Segment], axis: str, at: float = 0.0) -> list[Segment]:
    """The mirror image of an outline across the line x = at (axis "x": x -> 2*at - x) or y = at (axis "y")."""
    if axis not in ("x", "y"):
        raise OutlineError("mirror across x or y")

    def f(p: Point) -> Point:
        return (2 * at - p[0], p[1]) if axis == "x" else (p[0], 2 * at - p[1])
    out: list[Segment] = []
    for s in segs:
        out.append(("circle", f(s[1]), s[2]) if s[0] == "circle" else (s[0], *[f(p) for p in s[1:]]))
    return out


def mirror_axes(raw: Any) -> list[str]:
    """``mirror: x`` (copy at -x), ``y`` (copy at -y) or ``xy`` (both, and the corner opposite)."""
    if raw in (None, "", False):
        return []
    if raw not in ("x", "y", "xy"):
        raise OutlineError("mirror is x (also make the mirror image at -x), y (at -y) or xy (all four corners)")
    return list(raw)


def same_outline(a: Sequence[Segment], b: Sequence[Segment], tol: float = 1e-6) -> bool:
    """Whether two outlines cover the same place (same bounding box and area)."""
    (a0, a1), (b0, b1) = bbox(a), bbox(b)
    return all(abs(p - q) < tol for p, q in zip((*a0, *a1), (*b0, *b1), strict=True)) and abs(
        abs(area(a)) - abs(area(b))) < 1e-3


# ---------------------------------------------------------------------------------------- patterns --
PATTERN_TYPES = ("linear", "grid", "circle")


def pattern_moves(pat: dict | None, anchor: Point = (0.0, 0.0)) -> list[tuple[float, float, float, Point]]:
    """Copies of a shape as (dx, dy, rot_deg, about) moves, the shape itself first (0, 0, 0).

    * ``{type: linear, count, dx, dy}`` - `count` copies, each (dx, dy) on from the last;
    * ``{type: grid, count_x, count_y, dx, dy}`` - a grid starting at the shape;
    * ``{type: circle, count, center: [x, y], angle: 360, rotate: true}`` - copies turned about `center`
      (default the origin), spread evenly over `angle` degrees (a full turn by default); with ``rotate: false``
      each copy only moves (stays upright), which matters for slots, rectangles and outlines, not holes.
    """
    if not pat:
        return [(0.0, 0.0, 0.0, anchor)]
    if not isinstance(pat, dict) or pat.get("type") not in PATTERN_TYPES:
        raise OutlineError(f"pattern: type must be one of {', '.join(PATTERN_TYPES)}")
    kind = pat["type"]
    allowed = {"linear": {"count", "dx", "dy"}, "grid": {"count_x", "count_y", "dx", "dy"},
               "circle": {"count", "center", "angle", "rotate"}}[kind] | {"type"}
    unknown = set(pat) - allowed
    if unknown:
        raise OutlineError(f"pattern ({kind}): unknown keys {sorted(unknown)} (allowed: {sorted(allowed - {'type'})})")

    def count(key: str) -> int:
        try:
            n = int(pat.get(key, 0))
        except (TypeError, ValueError) as exc:
            raise OutlineError(f"pattern.{key} must be a whole number") from exc
        if n < 1 or n > 500:
            raise OutlineError(f"pattern.{key} must be 1..500 (is {n})")
        return n

    def num(key: str) -> float:
        try:
            return float(pat.get(key, 0) or 0)
        except (TypeError, ValueError) as exc:
            raise OutlineError(f"pattern.{key} must be a number (mm or degrees)") from exc

    if kind == "linear":
        n, dx, dy = count("count"), num("dx"), num("dy")
        if n > 1 and abs(dx) < EPS and abs(dy) < EPS:
            raise OutlineError("pattern (linear): give dx and/or dy")
        return [(k * dx, k * dy, 0.0, anchor) for k in range(n)]
    if kind == "grid":
        nx, ny, dx, dy = count("count_x"), count("count_y"), num("dx"), num("dy")
        if (nx > 1 and abs(dx) < EPS) or (ny > 1 and abs(dy) < EPS):
            raise OutlineError("pattern (grid): give dx for count_x > 1 and dy for count_y > 1")
        return [(i * dx, j * dy, 0.0, anchor) for j in range(ny) for i in range(nx)]
    n = count("count")
    centre = _pt(pat.get("center", [0, 0]), "pattern.center")
    sweep = num("angle") if "angle" in pat else 360.0
    if abs(sweep) < EPS or abs(sweep) > 360 + EPS:
        raise OutlineError("pattern (circle): angle must be in -360..360 and not 0")
    step = sweep / n if abs(abs(sweep) - 360) < EPS else (sweep / (n - 1) if n > 1 else 0.0)
    rotate = pat.get("rotate", True)
    if not isinstance(rotate, bool):
        raise OutlineError("pattern.rotate must be true or false")
    out = []
    for k in range(n):
        a = k * step
        p = _rot(anchor, centre, a)
        out.append((p[0] - anchor[0], p[1] - anchor[1], a if rotate else 0.0, anchor))
    return out


# ------------------------------------------------------------------------------------------- edges --
Box = tuple[tuple[float, float, float], tuple[float, float, float]]
WHERE = ("all", "top", "bottom", "vertical", "horizontal")
_AX = {"x": 0, "y": 1, "z": 2}


def check_selector(sel: Any) -> dict:
    """A valid edge selector as a mapping (a bare string is ``where``); raises OutlineError when malformed."""
    if isinstance(sel, str):
        sel = {"where": sel}
    if not isinstance(sel, dict) or not sel:
        raise OutlineError("edges: give a selector such as {where: top} or {near: [x, y, z]}")
    allowed = {"where", "axis", "at", "near", "within", "kind", "tol"}
    unknown = set(sel) - allowed
    if unknown:
        raise OutlineError(f"edges: unknown keys {sorted(unknown)} (allowed: {sorted(allowed)})")
    if sel.get("where", "all") not in WHERE:
        raise OutlineError(f"edges.where must be one of {', '.join(WHERE)}")
    if "axis" in sel and sel["axis"] not in _AX:
        raise OutlineError("edges.axis must be x, y or z")
    if "at" in sel:
        at = sel["at"]
        if not isinstance(at, dict) or len(at) != 1 or next(iter(at)) not in _AX:
            raise OutlineError("edges.at is one plane, like {z: 8}")
    if "near" in sel and (not isinstance(sel["near"], (list, tuple)) or len(sel["near"]) != 3):
        raise OutlineError("edges.near is [x, y, z]")
    if "within" in sel:
        w = sel["within"]
        if not isinstance(w, (list, tuple)) or len(w) != 2 or any(not isinstance(c, (list, tuple)) or len(c) != 3 for c in w):
            raise OutlineError("edges.within is [[x0, y0, z0], [x1, y1, z1]]")
    if "kind" in sel and sel["kind"] not in ("line", "curve"):
        raise OutlineError("edges.kind must be line or curve")
    try:
        float(sel.get("tol", 1.0))
        for v in list(sel.get("at", {}).values()) + list(sel.get("near", [])) + [c for p in sel.get("within", []) for c in p]:
            float(v)
    except (TypeError, ValueError) as exc:
        raise OutlineError("edges: positions and tol are numbers (mm)") from exc
    return dict(sel)


def select_edges(edges: Sequence[Box], sel: Any, body: Box, kinds: Sequence[str] | None = None, tol: float = 0.01) -> list[int]:
    """Indexes of the edges (each given by its bounding box in mm) that match a selector. Every key narrows the
    choice (they are ANDed):

    * ``where``: ``all`` | ``top`` / ``bottom`` (lying in the body's highest / lowest Z plane) | ``vertical``
      (straight, parallel to Z) | ``horizontal`` (lying in one Z plane);
    * ``axis``: ``x`` | ``y`` | ``z`` - straight edges parallel to that axis;
    * ``at``: ``{z: 8}`` (or x / y) - edges lying in that plane;
    * ``near``: ``[x, y, z]`` - edges passing within ``tol`` (default 1 mm) of the point;
    * ``within``: ``[[x0, y0, z0], [x1, y1, z1]]`` - edges wholly inside the box;
    * ``kind``: ``line`` | ``curve`` - only when the caller knows each edge's kind.
    """
    sel = check_selector(sel)
    where = sel.get("where", "all")
    (blo, bhi) = body
    near_tol = float(sel.get("tol", 1.0))

    def flat(lo, hi, ax: int, value: float | None = None) -> bool:
        if abs(hi[ax] - lo[ax]) > tol:
            return False
        return value is None or abs(lo[ax] - value) <= tol

    def straight_along(lo, hi, ax: int) -> bool:
        return all(abs(hi[i] - lo[i]) <= tol for i in range(3) if i != ax) and hi[ax] - lo[ax] > tol

    out = []
    for i, (lo, hi) in enumerate(edges):
        if where == "top" and not flat(lo, hi, 2, bhi[2]):
            continue
        if where == "bottom" and not flat(lo, hi, 2, blo[2]):
            continue
        if where == "vertical" and not straight_along(lo, hi, 2):
            continue
        if where == "horizontal" and not flat(lo, hi, 2):
            continue
        if "axis" in sel:
            if sel["axis"] not in _AX:
                raise OutlineError("edges.axis must be x, y or z")
            if not straight_along(lo, hi, _AX[sel["axis"]]):
                continue
        if "at" in sel:
            at = sel["at"]
            if not isinstance(at, dict) or len(at) != 1 or next(iter(at)) not in _AX:
                raise OutlineError("edges.at is one plane, like {z: 8}")
            k, v = next(iter(at.items()))
            if not flat(lo, hi, _AX[k], float(v)):
                continue
        if "near" in sel:
            p = sel["near"]
            if not isinstance(p, (list, tuple)) or len(p) != 3:
                raise OutlineError("edges.near is [x, y, z]")
            gap = math.sqrt(sum(max(lo[a] - float(p[a]), 0.0, float(p[a]) - hi[a]) ** 2 for a in range(3)))
            if gap > near_tol:
                continue
        if "within" in sel:
            w = sel["within"]
            if not isinstance(w, (list, tuple)) or len(w) != 2 or any(len(c) != 3 for c in w):
                raise OutlineError("edges.within is [[x0, y0, z0], [x1, y1, z1]]")
            a = [min(float(w[0][k]), float(w[1][k])) for k in range(3)]
            b = [max(float(w[0][k]), float(w[1][k])) for k in range(3)]
            if not all(a[k] - tol <= lo[k] and hi[k] <= b[k] + tol for k in range(3)):
                continue
        if "kind" in sel:
            if sel["kind"] not in ("line", "curve"):
                raise OutlineError("edges.kind must be line or curve")
            if kinds is None:
                raise OutlineError("edges.kind isn't available here; use where/axis/at/near/within")
            if kinds[i] != sel["kind"]:
                continue
        out.append(i)
    return out
