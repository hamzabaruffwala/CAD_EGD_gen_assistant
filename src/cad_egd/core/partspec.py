"""The part spec: one printable part described as a base shape plus features, with provenance on every number.

This is the README's M5 idea made concrete for quick print parts. A spec is a YAML or JSON file::

    schema: cad-egd/partspec@1
    name: Nayax adapter plate
    job: J-0006                      # optional, carried into the drawing and report
    material: PETG
    process: FDM
    units: mm

    dims:                            # every number used by the geometry, with where it came from
      plate_w:   {value: 90,  prov: assumed, source: "covers the est. 64 x 124 faceplate (scaled off photo)"}
      plate_h:   {value: 124, prov: assumed, source: "est. from listing photo"}
      t:         {value: 6,   prov: derived, source: "M4 x 10 csk screw into 5 mm insert"}
      reader_dx: {value: 67,  prov: read,    source: "Nayax VPOS Touch installation guide rev 1.3, p.6"}
      half_dx:   {expr: "reader_dx / 2", prov: derived}     # expressions over other dims

    base: {type: plate, width: plate_w, depth: plate_h, thickness: t, corner_radius: corner_r, bottom_chamfer: chamfer}

    features:
      - {id: reader-holes, type: hole, diameter: hole_d, depth: thru, from: top,
         pattern: {type: rect, dx: reader_dx, dy: reader_dy},
         countersink: {diameter: csk_d, angle: 90}}

Provenance (``prov``):

* ``read``    - taken from a document, datasheet, drawing or a measurement the customer sent (cite it);
* ``derived`` - calculated from other numbers or a design rule (an ``expr`` or a stated rule);
* ``assumed`` - a guess; it is listed under CONFIRM on the drawing and in the report until someone checks it.

A geometry parameter is a dim name, an inline dim mapping (``{value, prov, source}``) or an expression string
over dim names (``"plate_w / 2 - 6"``). Bare numbers are refused, except for the few parameters that are not
measurements (positions of exactly 0, countersink angles, pattern counts), so nothing is invented silently.

Coordinates: millimetres; the base sits on the print bed with its bottom face at z = 0 and is centred on the
origin in X and Y. "top" is the face at z = thickness (or height).

Beyond plates and cylinders (all optional additions to partspec@1, see docs/part-spec.md):

* ``base: {type: profile, outline: <path>, thickness}`` - any outline (lines and arcs) extruded upwards, for
  shapes like a teardrop map pin, a clip or a wedge seen from the side;
* ``base: {type: revolve, profile: <path in [r, z]>, angle}`` - a turned shape about the Z axis;
* features ``slot``, ``cutout`` (any outline cut in), ``pad`` (any outline built up on a face), ``fillet`` and
  ``chamfer`` (edges picked by where they are), and ``mirror`` (the part so far, about the YZ or XZ plane).

A *path* is a list of points ``[x, y]`` and arcs ``{via: [x, y], to: [x, y]}``, closed automatically; each
coordinate is a dim, an expression or 0 like any other parameter.
"""

from __future__ import annotations

import ast
import json
import math
import operator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import outline as O

SCHEMA = "cad-egd/partspec@1"
PROVENANCE = ("read", "derived", "assumed")
PROCESSES = {"FDM", "SLA", "SLS", "CNC", "laser", "other"}
BASE_TYPES = {"plate", "cylinder", "profile", "revolve"}
FEATURE_TYPES = {"hole", "pocket", "boss", "slot", "cutout", "pad", "fillet", "chamfer", "mirror"}
#: features that act on the part built so far, in order (the others are gathered: pads/bosses, then cuts)
ORDERED = {"fillet", "chamfer", "mirror"}
MIRROR_PLANES = {"yz": 0, "xz": 1}
FACES = {"top", "bottom"}
CONFIDENCE = ("low", "medium", "high")

#: parameters that may be plain numbers because they are conventions, not measurements
_PLAIN_OK = {"angle", "count"}


class SpecError(ValueError):
    """The spec is malformed or describes a part that cannot be built."""


# --------------------------------------------------------------------------------------------- dims
@dataclass
class Dim:
    name: str
    value: float
    prov: str
    source: str
    expr: str | None = None
    #: names of assumed dims this value depends on (itself included when assumed)
    assumed_inputs: tuple[str, ...] = ()

    @property
    def needs_confirm(self) -> bool:
        return bool(self.assumed_inputs)

    def as_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name, "value": self.value, "prov": self.prov, "source": self.source}
        if self.expr:
            d["expr"] = self.expr
        if self.assumed_inputs and self.prov != "assumed":
            d["depends_on_assumed"] = list(self.assumed_inputs)
        return d


_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.Pow: operator.pow, ast.Mod: operator.mod}
_FUNCS = {"min": min, "max": max, "abs": abs, "sqrt": math.sqrt, "round": round,
          "sin": lambda d: math.sin(math.radians(d)), "cos": lambda d: math.cos(math.radians(d)),
          "tan": lambda d: math.tan(math.radians(d))}


def expr_names(expr: str) -> set[str]:
    """Dim names an expression refers to (function names excluded)."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise SpecError(f"expression {expr!r} is not valid: {exc.msg}") from exc
    calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - calls


def eval_expr(expr: str, env: dict[str, float]) -> float:
    """Evaluate arithmetic over named values: + - * / ** %, parentheses, min/max/abs/sqrt/round, sin/cos/tan (degrees)."""

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise SpecError(f"expression {expr!r}: unknown dim '{node.id}'")
            return env[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            return _BINOPS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
            return float(_FUNCS[node.func.id](*[ev(a) for a in node.args]))
        raise SpecError(f"expression {expr!r}: only arithmetic on dims is allowed")

    try:
        return float(ev(ast.parse(expr, mode="eval")))
    except ZeroDivisionError as exc:
        raise SpecError(f"expression {expr!r} divides by zero") from exc
    except SyntaxError as exc:
        raise SpecError(f"expression {expr!r} is not valid: {exc.msg}") from exc


def _dim_from_mapping(name: str, raw: Any, where: str) -> tuple[dict, str | None]:
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: expected a mapping like {{value: 12, prov: read, source: '...'}}, got {raw!r}")
    unknown = set(raw) - {"value", "expr", "prov", "source", "note"}
    if unknown:
        raise SpecError(f"{where}: unknown keys {sorted(unknown)}")
    prov = raw.get("prov")
    if prov not in PROVENANCE:
        raise SpecError(f"{where}: prov must be one of {list(PROVENANCE)} (got {prov!r})")
    has_v, has_e = "value" in raw, "expr" in raw
    if has_v == has_e:
        raise SpecError(f"{where}: give exactly one of 'value' or 'expr'")
    if has_v and (isinstance(raw["value"], bool) or not isinstance(raw["value"], (int, float))):
        raise SpecError(f"{where}: value must be a number (got {raw['value']!r})")
    src = str(raw.get("source") or "").strip()
    if has_e:
        if prov != "derived":
            raise SpecError(f"{where}: an 'expr' dim is derived; set prov: derived")
        if not expr_names(str(raw["expr"])):
            raise SpecError(f"{where}: expression {raw['expr']!r} uses no dims; give it a value with a source instead")
        return raw, str(raw["expr"])
    if not src:
        raise SpecError(f"{where}: '{name}' needs a source (where the number came from, or why it was chosen)")
    return raw, None


def resolve_dims(raw_dims: dict) -> dict[str, Dim]:
    """Evaluate the dims table in dependency order; reject cycles, missing sources and unknown names."""
    if not isinstance(raw_dims, dict):
        raise SpecError("dims: expected a mapping of name -> {value|expr, prov, source}")
    pending: dict[str, tuple[dict, str | None]] = {}
    for name, raw in raw_dims.items():
        name = str(name)
        if not name.isidentifier():
            raise SpecError(f"dims: '{name}' is not a valid name (letters, digits, underscore)")
        if name in _FUNCS or name == "thru":
            raise SpecError(f"dims: '{name}' is a reserved word")
        pending[name] = _dim_from_mapping(name, raw, f"dims.{name}")
    out: dict[str, Dim] = {}
    for name, (_, e) in pending.items():
        if e:
            for n in expr_names(e):
                if n not in pending:
                    raise SpecError(f"dims.{name}: expression {e!r} refers to unknown dim '{n}'")
    while pending:
        progressed = False
        for name in list(pending):
            raw, e = pending[name]
            if e and not expr_names(e) <= set(out):
                continue
            if e:
                value = eval_expr(e, {k: d.value for k, d in out.items()})
                assumed = tuple(sorted({a for n in expr_names(e) for a in out[n].assumed_inputs}))
                src = str(raw.get("source") or "").strip() or f"= {e}"
            else:
                value = float(raw["value"])
                assumed = (name,) if raw["prov"] == "assumed" else ()
                src = str(raw["source"]).strip()
            out[name] = Dim(name, value, raw["prov"], src, e, assumed)
            del pending[name]
            progressed = True
        if not progressed:
            raise SpecError(f"dims: circular expressions between {sorted(pending)}")
    return out


# --------------------------------------------------------------------------------------------- params
@dataclass
class Param:
    """A resolved geometry parameter: its number and the dims it came from."""

    value: float
    text: str  # how the spec wrote it: a dim name, an expression or an inline value
    dims: tuple[str, ...] = ()
    assumed_inputs: tuple[str, ...] = ()

    @property
    def needs_confirm(self) -> bool:
        return bool(self.assumed_inputs)


class _Resolver:
    def __init__(self, dims: dict[str, Dim]):
        self.dims = dims
        self.inline: dict[str, Dim] = {}

    def param(self, raw: Any, where: str, plain_ok: bool = False, zero_ok: bool = False) -> Param:
        if isinstance(raw, bool):
            raise SpecError(f"{where}: expected a dim name or expression, got {raw!r}")
        if isinstance(raw, (int, float)):
            if plain_ok or (zero_ok and raw == 0):
                return Param(float(raw), f"{raw:g}")
            raise SpecError(f"{where}: bare number {raw!r}; name it in dims with prov and source "
                            f"(or write an inline {{value: {raw}, prov: ..., source: ...}})")
        if isinstance(raw, dict):
            name = f"{where}"
            mapping, e = _dim_from_mapping(name, raw, where)
            if e:
                return self.param(e, where)
            d = Dim(name, float(mapping["value"]), mapping["prov"], str(mapping["source"]).strip(), None,
                    (name,) if mapping["prov"] == "assumed" else ())
            self.inline[name] = d
            return Param(d.value, f"{d.value:g}", (name,), d.assumed_inputs)
        if isinstance(raw, str):
            s = raw.strip()
            if s in self.dims:
                d = self.dims[s]
                return Param(d.value, s, (s,), d.assumed_inputs)
            names = expr_names(s)
            if not names:
                if zero_ok and eval_expr(s, {}) == 0:
                    return Param(0.0, s)
                raise SpecError(f"{where}: {s!r} uses no dims; name the number in dims with prov and source")
            missing = names - set(self.dims)
            if missing:
                raise SpecError(f"{where}: unknown dim(s) {sorted(missing)}")
            v = eval_expr(s, {k: d.value for k, d in self.dims.items()})
            assumed = tuple(sorted({a for n in names for a in self.dims[n].assumed_inputs}))
            return Param(v, s, tuple(sorted(names)), assumed)
        raise SpecError(f"{where}: expected a dim name, expression or mapping, got {raw!r}")


# --------------------------------------------------------------------------------------------- spec
@dataclass
class Base:
    type: str
    params: dict[str, Param]
    outline: list = field(default_factory=list)          # profile: the outline; revolve: the [r, z] profile
    outline_params: list[Param] = field(default_factory=list)

    def p(self, key: str, default: float = 0.0) -> float:
        return self.params[key].value if key in self.params else default

    @property
    def height(self) -> float:
        if self.type in ("plate", "profile"):
            return self.p("thickness")
        if self.type == "revolve":
            return O.bbox(self.outline)[1][1]
        return self.p("height")

    def all_params(self) -> list[tuple[str, Param]]:
        return list(self.params.items()) + [("outline", p) for p in self.outline_params]


@dataclass
class Feature:
    id: str
    type: str
    face: str
    positions: list[tuple[float, float]]
    params: dict[str, Param]
    sub: dict[str, dict[str, Param]] = field(default_factory=dict)  # countersink / counterbore
    thru: bool = False
    thread: str = ""
    note: str = ""
    position_params: list[Param] = field(default_factory=list)
    pattern: dict[str, Any] = field(default_factory=dict)
    outline: list = field(default_factory=list)          # cutout / pad: the outline, relative to each position
    outline_params: list[Param] = field(default_factory=list)
    edges: dict[str, Any] = field(default_factory=dict)  # fillet / chamfer: which edges
    plane: str = ""                                      # mirror: yz or xz
    keep: bool = True                                    # mirror: keep the original (a symmetric part)

    def p(self, key: str, default: float = 0.0) -> float:
        return self.params[key].value if key in self.params else default

    def outlines(self) -> list[list]:
        """Slot / cutout / pad outlines placed at each position (mm, absolute)."""
        if self.type == "slot":
            return [O.slot(x, y, self.p("length"), self.p("width"), self.p("angle")) for x, y in self.positions]
        if self.type in ("cutout", "pad"):
            return [O.transform(self.outline, x, y) for x, y in self.positions]
        return []

    def all_params(self) -> list[tuple[str, Param]]:
        out = list(self.params.items())
        out += [("outline", p) for p in self.outline_params]
        for s, ps in self.sub.items():
            out += [(f"{s}.{k}", v) for k, v in ps.items()]
        out += [(f"position[{i}]", v) for i, v in enumerate(self.position_params)]
        for k, v in self.pattern.items():
            if isinstance(v, Param):
                out.append((f"pattern.{k}", v))
        return out

    @property
    def needs_confirm(self) -> bool:
        return any(p.needs_confirm for _, p in self.all_params())


@dataclass
class PartSpec:
    name: str
    material: str
    process: str
    units: str
    dims: dict[str, Dim]
    base: Base
    features: list[Feature]
    job: str = ""
    part_number: str = ""
    description: str = ""
    notes: list[str] = field(default_factory=list)
    print: dict[str, Any] = field(default_factory=dict)
    review: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    source_path: Path | None = None
    inline_dims: dict[str, Dim] = field(default_factory=dict)

    # ---- derived views of the spec
    def all_dims(self) -> list[Dim]:
        return list(self.dims.values()) + list(self.inline_dims.values())

    def assumptions(self) -> list[dict[str, Any]]:
        """Every assumed dim with the features that use it (directly or through expressions)."""
        used: dict[str, list[str]] = {}
        for f in self.features:
            for _, p in f.all_params():
                for a in p.assumed_inputs:
                    used.setdefault(a, []).append(f.id)
        for k, p in self.base.all_params():
            for a in p.assumed_inputs:
                used.setdefault(a, []).append(f"base.{k}")
        out = []
        for d in self.all_dims():
            if d.prov == "assumed":
                out.append({"name": d.name, "value": d.value, "source": d.source,
                            "used_by": sorted(dict.fromkeys(used.get(d.name, [])))})
        return out

    def expected_bbox(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        b = self.base
        if b.type in ("plate", "cylinder"):
            w, d = (b.p("width"), b.p("depth")) if b.type == "plate" else (b.p("diameter"), b.p("diameter"))
            lo, hi = [-w / 2, -d / 2, 0.0], [w / 2, d / 2, b.height]
        elif b.type == "profile":
            (x0, y0), (x1, y1) = O.bbox(b.outline)
            lo, hi = [x0, y0, 0.0], [x1, y1, b.height]
        else:
            lo, hi = _revolve_bbox(b.outline, b.p("angle", 360.0))
        for f in self.features:
            if f.type == "mirror":
                ax, o = MIRROR_PLANES[f.plane], f.p("offset")
                mlo, mhi = 2 * o - hi[ax], 2 * o - lo[ax]
                lo[ax], hi[ax] = (min(lo[ax], mlo), max(hi[ax], mhi)) if f.keep else (mlo, mhi)
                continue
            if f.type not in ("boss", "pad"):
                continue
            h = f.p("height")
            if f.type == "boss":
                r = f.p("diameter") / 2
                boxes = [((x - r, y - r), (x + r, y + r)) for x, y in f.positions]
            else:
                boxes = [O.bbox(o) for o in f.outlines()]
            for (x0, y0), (x1, y1) in boxes:
                lo[0], hi[0] = min(lo[0], x0), max(hi[0], x1)
                lo[1], hi[1] = min(lo[1], y0), max(hi[1], y1)
                if f.face == "top":
                    hi[2] = max(hi[2], b.height + h)
                else:
                    lo[2] = min(lo[2], -h)
        return (lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2])

    def expected_holes(self) -> list[dict[str, Any]]:
        """Plain cylindrical holes the check should find in the solid: position, diameter and feature id."""
        out: list[dict[str, Any]] = []
        for f in self.features:
            if f.type == "hole":
                for x, y in f.positions:
                    out.append({"feature": f.id, "x": x, "y": y, "diameter": f.p("diameter"), "face": f.face,
                                "thru": f.thru, "depth": None if f.thru else f.p("depth")})
            elif f.type == "mirror":
                key, o = "xy"[MIRROR_PLANES[f.plane]], f.p("offset")
                flipped = [{**h, key: 2 * o - h[key], "feature": h["feature"] + " (mirrored)"} for h in out]
                if f.keep:
                    flipped = [m for m in flipped if all(math.hypot(m["x"] - h["x"], m["y"] - h["y"]) > 1e-6 for h in out)]
                    out += flipped
                else:
                    out = flipped
        return out

    def plan(self) -> dict[str, Any]:
        """The fully numeric build plan the FreeCAD worker consumes (JSON-serialisable, no provenance)."""
        base: dict[str, Any] = {"type": self.base.type, **{k: p.value for k, p in self.base.params.items()}}
        if self.base.type in ("profile", "revolve"):
            base["outline"] = _plan_segs(self.base.outline)
            if self.base.type == "revolve":
                base["height"] = self.base.height
        feats = []
        for f in self.features:
            d: dict[str, Any] = {"id": f.id, "type": f.type, "face": f.face, "thru": f.thru,
                                 "positions": [list(p) for p in f.positions],
                                 **{k: p.value for k, p in f.params.items()},
                                 **{s: {k: p.value for k, p in ps.items()} for s, ps in f.sub.items()}}
            if f.type in ("slot", "cutout", "pad"):
                d["outlines"] = [_plan_segs(o) for o in f.outlines()]
            if f.type in ("fillet", "chamfer"):
                d["edges"] = f.edges
            if f.type == "mirror":
                d.update(plane=f.plane, keep=f.keep)
            feats.append(d)
        return {"name": self.name, "base": base, "features": feats}


def _plan_segs(segs: list) -> list:
    return [[s[0], *[list(p) for p in s[1:]]] if s[0] != "circle" else ["circle", list(s[1]), s[2]] for s in segs]


def _revolve_bbox(profile: list, angle: float) -> tuple[list[float], list[float]]:
    (r0, z0), (r1, z1) = O.bbox(profile)
    angs = [0.0, angle] + [a for a in (90.0, 180.0, 270.0) if a < angle]
    if angle >= 360:
        angs = [0.0, 90.0, 180.0, 270.0]
    xs = [r * math.cos(math.radians(a)) for r in (r0, r1) for a in angs]
    ys = [r * math.sin(math.radians(a)) for r in (r0, r1) for a in angs]
    return [min(xs), min(ys), z0], [max(xs), max(ys), z1]


_TOP_KEYS = {"schema", "name", "job", "part_number", "material", "process", "units", "description", "dims", "base",
             "features", "notes", "print", "review"}
_BASE_KEYS = {
    "plate": ({"width", "depth", "thickness"}, {"corner_radius", "bottom_chamfer", "top_chamfer"}),
    "cylinder": ({"diameter", "height"}, {"bottom_chamfer", "top_chamfer"}),
    "profile": ({"outline", "thickness"}, set()),
    "revolve": ({"profile"}, {"angle"}),
}
_FEAT_KEYS = {
    "hole": ({"diameter", "depth"}, {"lead_in"}, {"countersink", "counterbore"}),
    "pocket": ({"width", "length", "depth"}, {"corner_radius"}, set()),
    "boss": ({"diameter", "height"}, set(), set()),
    "slot": ({"length", "width", "depth"}, {"angle"}, set()),
    "cutout": ({"outline", "depth"}, set(), set()),
    "pad": ({"outline", "height"}, set(), set()),
    "fillet": ({"radius", "edges"}, set(), set()),
    "chamfer": ({"size", "edges"}, set(), set()),
    "mirror": ({"plane"}, {"keep", "offset"}, set()),
}
#: keys that are not measurements (no dims needed)
_NOT_PARAMS = {"outline", "profile", "edges", "plane", "keep"}
#: measurements that may be zero or negative (positions, angles)
_SIGNED = {"angle", "offset"}
_SUB_KEYS = {"countersink": ({"diameter"}, {"angle", "recess"}), "counterbore": ({"diameter", "depth"}, set())}
_COMMON_FEAT = {"id", "type", "from", "at", "pattern", "thread", "note"}


def _check_keys(raw: dict, required: set[str], optional: set[str], where: str) -> None:
    missing = required - set(raw)
    if missing:
        raise SpecError(f"{where}: missing {sorted(missing)}")
    unknown = set(raw) - required - optional
    if unknown:
        raise SpecError(f"{where}: unknown keys {sorted(unknown)} (allowed: {sorted(required | optional)})")


def _positions(raw: dict, r: _Resolver, where: str) -> tuple[list[tuple[float, float]], list[Param], dict[str, Any]]:
    at = raw.get("at", [0, 0])
    if not isinstance(at, list) or not at:
        raise SpecError(f"{where}.at: expected [x, y] or a list of [x, y]")
    pts_raw = [at] if not isinstance(at[0], list) else at
    pts, pparams = [], []
    for i, pt in enumerate(pts_raw):
        if not isinstance(pt, list) or len(pt) != 2:
            raise SpecError(f"{where}.at[{i}]: expected [x, y]")
        px = r.param(pt[0], f"{where}.at[{i}].x", zero_ok=True)
        py = r.param(pt[1], f"{where}.at[{i}].y", zero_ok=True)
        pparams += [px, py]
        pts.append((px.value, py.value))
    pat = raw.get("pattern")
    if pat is None:
        return pts, pparams, {}
    if not isinstance(pat, dict) or pat.get("type") not in {"rect", "circle", "linear"}:
        raise SpecError(f"{where}.pattern: type must be rect, circle or linear")
    kind = pat["type"]
    pinfo: dict[str, Any] = {"type": kind}
    out: list[tuple[float, float]] = []
    if kind == "rect":  # 4 points on a dx x dy rectangle centred on each 'at' point
        _check_keys(pat, {"type", "dx", "dy"}, set(), f"{where}.pattern")
        dx, dy = r.param(pat["dx"], f"{where}.pattern.dx"), r.param(pat["dy"], f"{where}.pattern.dy")
        pinfo.update(dx=dx, dy=dy)
        for cx, cy in pts:
            out += [(cx - dx.value / 2, cy - dy.value / 2), (cx + dx.value / 2, cy - dy.value / 2),
                    (cx + dx.value / 2, cy + dy.value / 2), (cx - dx.value / 2, cy + dy.value / 2)]
    elif kind == "circle":
        _check_keys(pat, {"type", "diameter", "count"}, {"start_angle"}, f"{where}.pattern")
        pd = r.param(pat["diameter"], f"{where}.pattern.diameter")
        n = int(r.param(pat["count"], f"{where}.pattern.count", plain_ok=True).value)
        a0 = r.param(pat.get("start_angle", 0), f"{where}.pattern.start_angle", plain_ok=True).value
        if n < 1:
            raise SpecError(f"{where}.pattern.count must be at least 1")
        pinfo.update(diameter=pd, count=n, start_angle=a0)
        for cx, cy in pts:
            for k in range(n):
                a = math.radians(a0 + 360.0 * k / n)
                out.append((cx + pd.value / 2 * math.cos(a), cy + pd.value / 2 * math.sin(a)))
    else:  # linear: count points along x (dx) and/or y (dy) starting at each 'at' point
        _check_keys(pat, {"type", "count"}, {"dx", "dy"}, f"{where}.pattern")
        n = int(r.param(pat["count"], f"{where}.pattern.count", plain_ok=True).value)
        dx = r.param(pat.get("dx", 0), f"{where}.pattern.dx", zero_ok=True)
        dy = r.param(pat.get("dy", 0), f"{where}.pattern.dy", zero_ok=True)
        pinfo.update(dx=dx, dy=dy, count=n)
        for cx, cy in pts:
            out += [(cx + k * dx.value, cy + k * dy.value) for k in range(n)]
    return out, pparams, pinfo


def _inside_base(base: Base, x: float, y: float, r: float) -> float:
    """Wall left between a circle of radius r at (x, y) and the base's outline (negative = breaks out). Profile and
    revolve bases are not checked here (inf): the solid check and the drawing show what was built."""
    if base.type == "cylinder":
        return base.p("diameter") / 2 - math.hypot(x, y) - r
    if base.type != "plate":
        return math.inf
    return min(base.p("width") / 2 - abs(x), base.p("depth") / 2 - abs(y)) - r


def parse_spec(raw: Any, source_path: Path | None = None, min_wall: float = 1.2) -> PartSpec:
    """Validate a spec mapping and resolve every parameter. Raises ``SpecError`` with the first problem found."""
    if not isinstance(raw, dict):
        raise SpecError("spec: expected a mapping at the top level")
    schema = raw.get("schema", SCHEMA)
    if schema != SCHEMA:
        raise SpecError(f"schema '{schema}' is not supported (expected {SCHEMA})")
    unknown = set(raw) - _TOP_KEYS
    if unknown:
        raise SpecError(f"spec: unknown keys {sorted(unknown)}")
    for k in ("name", "material", "process", "dims", "base"):
        if raw.get(k) in (None, ""):
            raise SpecError(f"spec: '{k}' is required")
    units = str(raw.get("units", "mm"))
    if units != "mm":
        raise SpecError("units: only mm is supported")
    process = str(raw["process"])
    if process not in PROCESSES:
        raise SpecError(f"process '{process}' is not one of {sorted(PROCESSES)}")

    dims = resolve_dims(raw["dims"])
    r = _Resolver(dims)

    # base
    braw = raw["base"]
    if not isinstance(braw, dict) or braw.get("type") not in BASE_TYPES:
        raise SpecError(f"base.type must be one of {sorted(BASE_TYPES)}")
    req, opt = _BASE_KEYS[braw["type"]]
    _check_keys(braw, req | {"type"}, opt, "base")
    base = Base(braw["type"], {k: r.param(v, f"base.{k}", plain_ok=(k in _PLAIN_OK)) for k, v in braw.items()
                               if k != "type" and k not in _NOT_PARAMS})
    for k, p in base.params.items():
        if k in _SIGNED:
            continue
        if p.value < 0 or (k in req and p.value <= 0):
            raise SpecError(f"base.{k} must be positive (is {p.value:g})")
    if base.type in ("profile", "revolve"):
        key = "outline" if base.type == "profile" else "profile"
        base.outline, base.outline_params = _parse_outline(braw[key], r, f"base.{key}")
        if base.type == "revolve":
            (r0, z0), _ = O.bbox(base.outline)
            if min(x for x, _ in O.sample(base.outline)) < -1e-9 or r0 < -1e-9:
                raise SpecError("base.profile: a revolve profile is [r, z] with r >= 0 (it turns about the Z axis)")
            if abs(z0) > 1e-6:
                raise SpecError(f"base.profile: the lowest z is {z0:g}; it must be 0 (the base sits on the print bed)")
            a = base.p("angle", 360.0)
            if not 0 < a <= 360:
                raise SpecError("base.angle must be more than 0 and up to 360 degrees")
    if base.type == "plate":
        half = min(base.p("width"), base.p("depth")) / 2
        if base.p("corner_radius") >= half:
            raise SpecError("base.corner_radius must be less than half the smaller side")
    for k in ("bottom_chamfer", "top_chamfer"):
        if base.p(k) and base.p(k) >= base.height / 2:
            raise SpecError(f"base.{k} must be less than half the height")

    # features
    feats: list[Feature] = []
    ids: set[str] = set()
    warnings: list[str] = []
    for i, fraw in enumerate(raw.get("features") or [], start=1):
        where = f"features[{i}]"
        if not isinstance(fraw, dict) or fraw.get("type") not in FEATURE_TYPES:
            raise SpecError(f"{where}.type must be one of {sorted(FEATURE_TYPES)}")
        kind = fraw["type"]
        fid = str(fraw.get("id") or f"{kind}-{i}")
        where = f"features[{i}] ({fid})"
        if fid in ids:
            raise SpecError(f"{where}: id '{fid}' is used twice")
        ids.add(fid)
        req, opt, subs = _FEAT_KEYS[kind]
        _check_keys(fraw, req | {"type"}, opt | subs | ({"id", "note"} if kind in ORDERED else _COMMON_FEAT), where)
        face = str(fraw.get("from", "top"))
        if face not in FACES:
            raise SpecError(f"{where}.from must be top or bottom")
        thru = False
        params: dict[str, Param] = {}
        for k in req | opt:
            if k not in fraw or k in _NOT_PARAMS:
                continue
            if k == "depth" and fraw[k] == "thru":
                if kind == "boss":
                    raise SpecError(f"{where}: a boss has no depth")
                thru = True
                continue
            params[k] = r.param(fraw[k], f"{where}.{k}", plain_ok=(k in _PLAIN_OK), zero_ok=(k in _SIGNED))
            if k in _SIGNED:
                continue
            if params[k].value < 0 or (k in req and params[k].value <= 0):
                raise SpecError(f"{where}.{k} must be positive (is {params[k].value:g})")
        sub: dict[str, dict[str, Param]] = {}
        for s in subs:
            if s not in fraw:
                continue
            if not isinstance(fraw[s], dict):
                raise SpecError(f"{where}.{s}: expected a mapping")
            sreq, sopt = _SUB_KEYS[s]
            _check_keys(fraw[s], sreq, sopt, f"{where}.{s}")
            sub[s] = {k: r.param(v, f"{where}.{s}.{k}", plain_ok=(k in _PLAIN_OK)) for k, v in fraw[s].items()}
        if "countersink" in sub and "counterbore" in sub:
            raise SpecError(f"{where}: a hole has either a countersink or a counterbore, not both")
        positions, pparams, pinfo = ([], [], {}) if kind in ORDERED else _positions(fraw, r, where)
        f = Feature(fid, kind, face, positions, params, sub, thru, str(fraw.get("thread", "")), str(fraw.get("note", "")),
                    pparams, pinfo)
        if kind in ("cutout", "pad"):
            f.outline, f.outline_params = _parse_outline(fraw["outline"], r, f"{where}.outline")
        if kind in ("fillet", "chamfer"):
            try:
                f.edges = O.check_selector(fraw["edges"])
            except O.OutlineError as exc:
                raise SpecError(f"{where}: {exc}") from exc
        if kind == "mirror":
            if fraw["plane"] not in MIRROR_PLANES:
                raise SpecError(f"{where}.plane must be yz (mirror across X) or xz (mirror across Y)")
            if not isinstance(fraw.get("keep", True), bool):
                raise SpecError(f"{where}.keep is true (add the mirror image) or false (flip)")
            f.plane, f.keep = fraw["plane"], fraw.get("keep", True)
        try:
            _validate_feature(f, base, where, min_wall, warnings)
        except O.OutlineError as exc:
            raise SpecError(f"{where}: {exc}") from exc
        feats.append(f)

    pr = raw.get("print") or {}
    if not isinstance(pr, dict):
        raise SpecError("print: expected a mapping")
    review = raw.get("review") or {}
    if not isinstance(review, dict):
        raise SpecError("review: expected a mapping")
    conf = review.get("confidence")
    if conf is not None and conf not in CONFIDENCE:
        raise SpecError(f"review.confidence must be one of {list(CONFIDENCE)}")
    for k in ("open_questions", "library_search"):
        if k in review and not isinstance(review[k], list):
            raise SpecError(f"review.{k}: expected a list")

    return PartSpec(
        name=str(raw["name"]), material=str(raw["material"]), process=process, units=units, dims=dims, base=base,
        features=feats, job=str(raw.get("job") or ""), part_number=str(raw.get("part_number") or ""),
        description=str(raw.get("description") or "").strip(), notes=[str(n) for n in raw.get("notes") or []],
        print=pr, review=review, warnings=warnings, source_path=source_path, inline_dims=dict(r.inline),
    )


def _parse_outline(raw: Any, r: _Resolver, where: str) -> tuple[list, list[Param]]:
    got: list[Param] = []

    def num(v: Any, w: str) -> float:
        p = r.param(v, w, zero_ok=True)
        got.append(p)
        return p.value
    try:
        return O.parse_path(raw, where, num), got
    except O.OutlineError as exc:
        raise SpecError(str(exc)) from exc


def _outline_wall(base: Base, segs: list) -> float:
    """Wall left between an outline and a plate's or cylinder's edge (inf for other bases: not checked)."""
    pts = O.sample(segs)
    if base.type == "plate":
        return min(min(base.p("width") / 2 - abs(x), base.p("depth") / 2 - abs(y)) for x, y in pts)
    if base.type == "cylinder":
        return min(base.p("diameter") / 2 - math.hypot(x, y) for x, y in pts)
    return math.inf


def _validate_feature(f: Feature, base: Base, where: str, min_wall: float, warnings: list[str]) -> None:
    h = base.height
    if f.type in ORDERED:
        return
    if f.type in ("slot", "cutout"):
        if not f.thru and f.p("depth") >= h:
            raise SpecError(f"{where}: depth reaches through the base; use depth: thru")
        for o, (x, y) in zip(f.outlines(), f.positions, strict=True):
            wall = _outline_wall(base, o)
            if wall < 0:
                raise SpecError(f"{where}: the {f.type} at ({x:g}, {y:g}) breaks out of the base")
            if wall < min_wall:
                warnings.append(f"{where}: only {wall:.2f} mm wall between the {f.type} and the edge (min {min_wall:g})")
        return
    if f.type == "pad":
        for o, (x, y) in zip(f.outlines(), f.positions, strict=True):
            if base.type in ("plate", "cylinder") and _outline_wall(base, o) < -max(
                    O.bbox(o)[1][0] - O.bbox(o)[0][0], O.bbox(o)[1][1] - O.bbox(o)[0][1]):
                raise SpecError(f"{where}: the pad at ({x:g}, {y:g}) doesn't touch the base")
        return
    if f.type == "hole":
        d = f.p("diameter")
        if not f.thru and f.p("depth") > h:
            raise SpecError(f"{where}: depth {f.p('depth'):g} is more than the base height {h:g}; use depth: thru")
        if not f.thru and h - f.p("depth") < 0.6:
            warnings.append(f"{where}: only {h - f.p('depth'):.2f} mm of skin left below the blind hole")
        outer = d
        cs = f.sub.get("countersink")
        if cs:
            cd = cs["diameter"].value
            if cd <= d:
                raise SpecError(f"{where}: countersink diameter must be larger than the hole")
            ang = cs.get("angle", Param(90.0, "90")).value
            if not 30 <= ang <= 150:
                raise SpecError(f"{where}: countersink angle {ang:g} is outside 30..150 degrees")
            depth = (cd - d) / 2 / math.tan(math.radians(ang / 2)) + (cs["recess"].value if "recess" in cs else 0)
            if depth >= h:
                raise SpecError(f"{where}: countersink is deeper ({depth:.2f}) than the base ({h:g})")
            outer = cd
        cb = f.sub.get("counterbore")
        if cb:
            if cb["diameter"].value <= d:
                raise SpecError(f"{where}: counterbore diameter must be larger than the hole")
            if cb["depth"].value >= h:
                raise SpecError(f"{where}: counterbore is as deep as the base")
            outer = cb["diameter"].value
        if "lead_in" in f.params:
            outer = max(outer, d + 2 * f.p("lead_in"))
        r = outer / 2
    elif f.type == "pocket":
        if not f.thru and f.p("depth") >= h:
            raise SpecError(f"{where}: pocket depth reaches through the base; use depth: thru")
        if f.p("corner_radius") * 2 > min(f.p("width"), f.p("length")):
            raise SpecError(f"{where}: corner_radius is more than half the pocket's smaller side")
        r = 0.0
        for x, y in f.positions:
            wall = _rect_wall(base, x, y, f.p("width"), f.p("length"))
            if wall < 0:
                raise SpecError(f"{where}: pocket at ({x:g}, {y:g}) breaks out of the base")
            if wall < min_wall:
                warnings.append(f"{where}: only {wall:.2f} mm wall between the pocket and the edge (min {min_wall:g})")
        return
    else:  # boss
        r = f.p("diameter") / 2
        for x, y in f.positions:
            if _inside_base(base, x, y, r) < 0:
                raise SpecError(f"{where}: boss at ({x:g}, {y:g}) overhangs the base")
        return
    for x, y in f.positions:
        wall = _inside_base(base, x, y, r)
        if wall < 0:
            raise SpecError(f"{where}: hole at ({x:g}, {y:g}) breaks out of the base")
        if wall < min_wall:
            warnings.append(f"{where}: only {wall:.2f} mm wall between the hole at ({x:g}, {y:g}) and the edge "
                            f"(min {min_wall:g})")


def _rect_wall(base: Base, x: float, y: float, w: float, ln: float) -> float:
    if base.type not in ("plate", "cylinder"):
        return math.inf
    if base.type == "cylinder":
        far = max(math.hypot(x + sx * w / 2, y + sy * ln / 2) for sx in (-1, 1) for sy in (-1, 1))
        return base.p("diameter") / 2 - far
    return min(base.p("width") / 2 - abs(x) - w / 2, base.p("depth") / 2 - abs(y) - ln / 2)


def load_spec(path: str | Path) -> PartSpec:
    """Load a ``.yaml``/``.yml``/``.json`` spec file."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    try:
        raw = json.loads(text) if path.suffix.lower() == ".json" else yaml.safe_load(text)
    except (yaml.YAMLError, json.JSONDecodeError) as exc:
        raise SpecError(f"{path}: not valid {'JSON' if path.suffix.lower() == '.json' else 'YAML'} ({exc})") from exc
    try:
        return parse_spec(raw, source_path=path.resolve())
    except SpecError as exc:
        raise SpecError(f"{path.name}: {exc}") from exc
