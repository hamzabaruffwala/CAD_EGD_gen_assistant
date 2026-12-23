"""Single-part drawing sheet: front, plan, end view and isometric, dimensions, feature table, notes, title block.

The views come from FreeCAD's TechDraw hidden-line projection (``TechDraw.projectEx``, run by the worker);
the sheet itself is laid out here in plain Python and written as SVG and PDF (``sheet.Canvas``), so the
layout is tested without FreeCAD.

Conventions on the sheet:

* first-angle projection: the plan (view from above) sits below the front view, the end view (from the
  left) sits to the right of it;
* overall sizes and rectangular hole patterns are dimensioned on the views; every hole and pocket is tagged
  with a letter that refers to the feature table (size, depth, countersink/counterbore, thread);
* values that depend on an **assumed** dim carry a ``*`` and every assumed dim is listed under
  "CONFIRM BEFORE PRINTING" with its source;
* text heights follow the output profile (``report-a4`` by default: 7 mm dimensions, 5 mm notes).
"""

from __future__ import annotations

import contextvars
import datetime as _dt
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..adapters.freecad import runtime
from ..config.project import OUTPUT_PROFILES
from ..core import outline as O
from ..core.partspec import Feature, Param, PartSpec
from .sheet import CENTRE, HIDDEN, THICK, THIN, Canvas, Style, text_width

SHEETS = {"A3": (420.0, 297.0), "A4": (297.0, 210.0), "A2": (594.0, 420.0)}
SCALES = [10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05, 0.02]

#: view frames (right, up, toward-the-viewer) in part coordinates: z up, part on the bed at z = 0
VIEW_FRAMES = {
    "front": ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    "plan": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "end": ((0, -1, 0), (0, 0, 1), (-1, 0, 0)),
    "iso": ((1 / math.sqrt(2), 1 / math.sqrt(2), 0), (-1 / math.sqrt(6), 1 / math.sqrt(6), 2 / math.sqrt(6)),
            (1 / math.sqrt(3), -1 / math.sqrt(3), 1 / math.sqrt(3))),
}
VIEW_LABELS = {"front": "FRONT", "plan": "PLAN", "end": "END VIEW", "iso": "ISOMETRIC"}
GREY = "#555555"


def project(solid: str | Path, python: str | Path | None = None, deflection: float = 0.05) -> dict[str, Any]:
    views = [{"name": n, "right": list(r), "up": list(u), "toward": list(t)} for n, (r, u, t) in VIEW_FRAMES.items()]
    return runtime.run("project", {"path": str(Path(solid).resolve()), "views": views, "deflection": deflection}, python=python)


def scale_label(s: float) -> str:
    return f"{s:g}:1" if s >= 1 else f"1:{1 / s:g}"


def fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


#: concept sheets are for the customer: no "*" marks, because there is no CONFIRM list to explain them
_plain: contextvars.ContextVar[bool] = contextvars.ContextVar("plain", default=False)


def _ptext(p: Param) -> str:
    return fmt(p.value) + ("*" if p.needs_confirm and not _plain.get() else "")


# ------------------------------------------------------------------------------------------- content
@dataclass
class TableRow:
    tag: str
    text: str
    confirm: bool
    positions: list[tuple[float, float]]
    half: tuple[float, float]  # half extents of the outline (radius, radius for round features) for the leader start


def feature_rows(spec: PartSpec) -> list[TableRow]:
    rows = []
    for i, f in enumerate(spec.features):
        tag = chr(ord("A") + i) if i < 26 else f"A{i - 25}"
        rows.append(TableRow(tag, describe(f), f.needs_confirm, f.positions, _half_extents(f)))
    return rows


def _half_extents(f: Feature) -> tuple[float, float]:
    if f.type == "pocket":
        return f.p("width") / 2, f.p("length") / 2
    if f.type in ("slot", "cutout", "pad"):
        (x0, y0), (x1, y1) = O.bbox(f.outlines()[0])
        return (x1 - x0) / 2, (y1 - y0) / 2
    if f.type in ("fillet", "chamfer", "mirror"):
        return 0.0, 0.0
    r = f.p("diameter") / 2
    if "countersink" in f.sub:
        r = f.sub["countersink"]["diameter"].value / 2
    elif "counterbore" in f.sub:
        r = f.sub["counterbore"]["diameter"].value / 2
    return r, r


def describe(f: Feature) -> str:
    n = len(f.positions)
    q = f"{n}× " if n > 1 else ""
    face = "" if f.face == "top" else " from bottom"
    if f.type == "hole":
        s = f"{q}Ø{_ptext(f.params['diameter'])} " + ("THRU" if f.thru else f"× {_ptext(f.params['depth'])} deep")
        cs = f.sub.get("countersink")
        if cs:
            ang = cs.get("angle")
            s += f", csk Ø{_ptext(cs['diameter'])} × {fmt(ang.value) if ang else '90'}°"
            if "recess" in cs:
                s += f" ({_ptext(cs['recess'])} below face)"
        cb = f.sub.get("counterbore")
        if cb:
            s += f", c'bore Ø{_ptext(cb['diameter'])} × {_ptext(cb['depth'])}"
        if "lead_in" in f.params:
            s += f", lead-in {_ptext(f.params['lead_in'])} × 45°"
    elif f.type == "pocket":
        s = f"{q}pocket {_ptext(f.params['width'])} × {_ptext(f.params['length'])}"
        if "corner_radius" in f.params:
            s += f" R{_ptext(f.params['corner_radius'])}"
        s += " THRU" if f.thru else f" × {_ptext(f.params['depth'])} deep"
    elif f.type == "boss":
        s = f"{q}boss Ø{_ptext(f.params['diameter'])} × {_ptext(f.params['height'])} high"
    elif f.type == "slot":
        s = f"{q}slot {_ptext(f.params['length'])} × {_ptext(f.params['width'])}"
        if f.p("angle"):
            s += f" at {fmt(f.p('angle'))}°"
        s += " THRU" if f.thru else f" × {_ptext(f.params['depth'])} deep"
    elif f.type == "cutout":
        s = f"{q}cutout (outline on the plan)" + (" THRU" if f.thru else f" × {_ptext(f.params['depth'])} deep")
    elif f.type == "pad":
        s = f"{q}raised pad (outline on the plan) × {_ptext(f.params['height'])} high"
    elif f.type in ("fillet", "chamfer"):
        size = f"R{_ptext(f.params['radius'])}" if f.type == "fillet" else f"{_ptext(f.params['size'])} × 45°"
        return f"{f.type} {size} on {_edges_text(f.edges)}" + (f" ({f.note})" if f.note else "")
    else:  # mirror
        plane = "YZ plane (left-right)" if f.plane == "yz" else "XZ plane (front-back)"
        at = f" at {_ptext(f.params['offset'])}" if "offset" in f.params and f.p("offset") else ""
        return (f"{'mirrored' if f.keep else 'flipped'} about the {plane}{at}"
                + (" (symmetric part)" if f.keep else "") + (f" ({f.note})" if f.note else ""))
    s += face
    if f.thread:
        s += f" - {f.thread}"
    kind = f.pattern.get("type")
    if kind == "rect":
        pass  # spacing is dimensioned on the plan
    elif kind == "circle":
        s += f" on PCD {_ptext(f.pattern['diameter'])}, equally spaced from {fmt(f.pattern.get('start_angle', 0))}°"
    elif kind == "linear":
        steps = [f"{a} {_ptext(f.pattern[a])}" for a in ("dx", "dy") if f.pattern[a].value]
        x, y = f.positions[0]
        s += f" from X{fmt(x)} Y{fmt(y)}, pitch " + " ".join(steps)
    elif n == 1 and (f.positions[0] != (0.0, 0.0)):
        x, y = f.positions[0]
        s += f" at X{fmt(x)} Y{fmt(y)}"
    elif n > 1 and not kind:
        s += " at " + ", ".join(f"({fmt(x)}, {fmt(y)})" for x, y in f.positions[:6]) + (" ..." if n > 6 else "")
    return s + (f" ({f.note})" if f.note else "")


def _edges_text(sel: dict) -> str:
    where = sel.get("where", "all")
    parts = [{"all": "all edges", "top": "top edges", "bottom": "bottom edges", "vertical": "vertical edges",
              "horizontal": "horizontal edges"}[where]]
    if "axis" in sel:
        parts.append(f"along {sel['axis'].upper()}")
    if "at" in sel:
        k, v = next(iter(sel["at"].items()))
        parts.append(f"at {k.upper()}{fmt(float(v))}")
    if "near" in sel:
        parts.append("near (" + ", ".join(fmt(float(c)) for c in sel["near"]) + ")")
    if "within" in sel:
        parts.append("in the marked region")
    if sel.get("kind") == "line":
        parts.append("(straight)")
    elif sel.get("kind") == "curve":
        parts.append("(curved)")
    return " ".join(parts)


def wrap(text: str, width: float, size: float) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if cur and text_width(trial, size) > width:
            lines.append(cur)
            cur = "    " + w
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


# ------------------------------------------------------------------------------------------- dimensions
class Dims:
    def __init__(self, c: Canvas, size: float):
        self.c, self.size = c, size
        self.arrow = max(2.5, size * 0.5)

    def horizontal(self, x1: float, x2: float, y_feat: float, y_dim: float, text: str) -> None:
        c, up = self.c, y_dim > y_feat
        sgn = 1 if up else -1
        for x in (x1, x2):
            c.line(x, y_feat + sgn * 1.0, x, y_dim + sgn * 1.5)
        c.line(x1, y_dim, x2, y_dim)
        c.arrow((x1, y_dim), (x1 + 1, y_dim), self.arrow, self.arrow / 3)
        c.arrow((x2, y_dim), (x2 - 1, y_dim), self.arrow, self.arrow / 3)
        c.text((x1 + x2) / 2, y_dim + 1.2, text, self.size, "middle")

    def vertical(self, y1: float, y2: float, x_feat: float, x_dim: float, text: str) -> None:
        c, right = self.c, x_dim > x_feat
        sgn = 1 if right else -1
        for y in (y1, y2):
            c.line(x_feat + sgn * 1.0, y, x_dim + sgn * 1.5, y)
        c.line(x_dim, y1, x_dim, y2)
        c.arrow((x_dim, y1), (x_dim, y1 + 1), self.arrow, self.arrow / 3)
        c.arrow((x_dim, y2), (x_dim, y2 - 1), self.arrow, self.arrow / 3)
        c.text(x_dim - 1.2, (y1 + y2) / 2, text, self.size, "middle", rotate=90)


# ------------------------------------------------------------------------------------------- sheet
@dataclass
class _Layout:
    sheet: str
    scale: float
    cells: dict[str, tuple[float, float, float, float]]
    iso_scale: float | None
    strip_h: float


def _text_lines(spec: PartSpec | None, rows: list[TableRow], width: float, t_note: float) -> list[tuple[str, bool]]:
    """(text, bold) lines for the bottom strip: feature table, notes, CONFIRM list."""
    lines: list[tuple[str, bool]] = []
    if rows:
        lines.append(("FEATURES" if spec else "FEATURES (measured from the solid)", True))
        for r in rows:
            lines += [(ln, False) for ln in wrap(f"{r.tag}  {r.text}", width, t_note)]
    lines.append(("NOTES", True))
    for i, n in enumerate(_notes(spec), start=1):
        lines += [(ln, False) for ln in wrap(f"{i}. {n}", width, t_note)]
    if spec:
        confirm = spec.assumptions()
        lines.append(("CONFIRM BEFORE PRINTING (* = depends on an assumed value)" if confirm
                      else "CONFIRM: no assumed dimensions", True))
        for a in confirm:
            lines += [(ln, False) for ln in wrap(f"* {a['name']} = {fmt(a['value'])}: {a['source']}", width, t_note)]
    return lines


def _plan_layout(sheet: str, size_of: dict[str, tuple[float, float]], n_pat: int, strip_h: float, sizes: dict[str, float],
                 margin: float) -> _Layout:
    W, H = SHEETS[sheet]
    t_dim, t_lab = sizes["dimension"], sizes["labels"]
    slot = t_dim * 1.8
    L = t_lab + 5  # label under a view
    pad = 4.0
    ax0, ay0, ax1, ay1 = margin, margin + strip_h, W - margin, H - margin
    fw, fh = size_of["front"]
    pw, ph = size_of["plan"]
    ew, eh = size_of["end"]
    # margins each view needs for its dimensions (left, right, below, above)
    plan_l, plan_r = slot + t_dim + pad, max(n_pat, 0) * slot + t_dim + pad + (0 if n_pat else 0)
    plan_b, plan_t = slot + t_dim + pad + L, max(n_pat, 0) * slot + t_dim + pad
    front_r = slot + t_dim + pad
    for s in SCALES:
        col1 = max(fw, pw) * s + plan_l + max(plan_r, front_r)
        row1 = max(fh, eh) * s + 2 * pad + L
        row2 = ph * s + plan_b + plan_t
        col2 = ew * s + 2 * pad
        if col1 + col2 <= ax1 - ax0 and row1 + row2 <= ay1 - ay0:
            break
    cells = {
        "front": (ax0 + plan_l, ay1 - row1 + L + pad, ax0 + col1 - max(plan_r, front_r), ay1 - pad),
        "plan": (ax0 + plan_l, ay1 - row1 - plan_t - ph * s, ax0 + col1 - max(plan_r, front_r), ay1 - row1 - plan_t),
        "end": (ax0 + col1 + pad, ay1 - row1 + L + pad, ax0 + col1 + pad + ew * s, ay1 - pad),
    }
    # isometric: the larger of the free areas right of the plan row and right of the end view
    iw, ih = size_of["iso"]
    options = [(ax0 + col1, ay0, ax1, ay1 - row1), (ax0 + col1 + col2, ay1 - row1, ax1, ay1)]
    iso_scale, best = None, None
    for (x0, y0, x1, y1) in options:
        k = next((k for k in SCALES if k <= s and iw * k <= x1 - x0 - 2 * pad and ih * k + L + 2 * pad <= y1 - y0), None)
        if k and (iso_scale is None or k > iso_scale):
            cx, cy = (x0 + x1) / 2, (y0 + L + y1) / 2
            iso_scale, best = k, (cx - iw * k / 2, cy - ih * k / 2, cx + iw * k / 2, cy + ih * k / 2)
    if best:
        cells["iso"] = best
    return _Layout(sheet, s, cells, iso_scale, strip_h)


def make_sheet(views: dict[str, Any], spec: PartSpec | None = None, measure: dict[str, Any] | None = None,
               profile: str = "report-a4", sheet: str | None = None, title: str = "", date: str | None = None,
               source_name: str = "", concept: bool = False) -> Canvas:
    """Lay out one part on one sheet. ``views`` is the worker's ``project`` reply (``views`` map).

    With ``sheet=None`` the smallest of A3 / A2 that shows the part at 1:1 or larger is used (A2 when even
    that cannot reach 1:1 at the profile's text heights).

    ``concept=True`` is the customer's proof-of-concept sheet: the diagram and its overall sizes only (visible
    lines, no hidden lines, no feature table, notes, CONFIRM list or ``*`` marks) with a small title block.
    """
    token = _plain.set(concept)
    try:
        return _make_sheet(views, spec, measure, profile, sheet, title, date, source_name, concept)
    finally:
        _plain.reset(token)


CONCEPT_BLOCK_H = 17.0


def _concept_block(c: Canvas, x: float, y: float, w: float, spec: PartSpec | None, title: str, scale: str,
                   date: str | None, t_title: float = 5.0, t_small: float = 2.8) -> None:
    c.rect(x, y, w, CONCEPT_BLOCK_H, THICK)
    date = date or _dt.date.today().isoformat()
    c.text(x + 3, y + CONCEPT_BLOCK_H - 2.5 - t_title, title, _fit(title, t_title, w - 6, True), bold=True)
    mat = spec.material if spec else ""
    c.text(x + 3, y + 5.4, "PRELIMINARY CONCEPT FOR APPROVAL" + (f"  ·  {mat}" if mat else ""),
           _fit("PRELIMINARY CONCEPT FOR APPROVAL" + (f"  ·  {mat}" if mat else ""), t_small, w - 6), colour="#b00000")
    c.text(x + 3, y + 1.6, f"Scale {scale}  ·  mm  ·  {date}", _fit(f"Scale {scale}  ·  mm  ·  {date}", t_small, w - 6),
           colour=GREY)


def _make_sheet(views: dict[str, Any], spec: PartSpec | None, measure: dict[str, Any] | None, profile: str,
                sheet: str | None, title: str, date: str | None, source_name: str, concept: bool) -> Canvas:
    sizes = {k: v * 1000 for k, v in OUTPUT_PROFILES[profile].items()}
    t_dim, t_note, t_lab, t_tag = sizes["dimension"], sizes["notes"], sizes["labels"], sizes["balloons"]
    title = title or (spec.name if spec else "Part")
    rows = [] if concept else (feature_rows(spec) if spec else _measured_rows(measure or {}))
    m = 10.0
    size_of = {n: (v["bbox"][1][0] - v["bbox"][0][0], v["bbox"][1][1] - v["bbox"][0][1]) for n, v in views.items()}
    n_pat = sum(1 for f in (spec.features if spec else []) if f.pattern.get("type") == "rect")
    line_h = t_note * 1.6

    def plan_for(name: str) -> tuple[_Layout, list[tuple[str, bool]], float]:
        W, _ = SHEETS[name]
        if concept:
            return _plan_layout(name, size_of, n_pat, CONCEPT_BLOCK_H + 3, sizes, m), [], min(120.0, (W - 2 * m) * 0.45)
        tb_w = min(190.0, (W - 2 * m) * 0.45)
        lines = _text_lines(spec, rows, W - 2 * m - tb_w - 8, t_note)
        strip = max(_title_block_height(t_note, t_lab), len(lines) * line_h + 6)
        return _plan_layout(name, size_of, n_pat, strip, sizes, m), lines, tb_w

    if sheet:
        lay, lines, tb_w = plan_for(sheet)
    else:
        for name in ("A3", "A2"):
            lay, lines, tb_w = plan_for(name)
            if lay.scale >= 1:
                break
    W, H = SHEETS[lay.sheet]
    s = lay.scale
    c = Canvas(W, H, title)
    c.rect(m, m, W - 2 * m, H - 2 * m, THICK)
    strip_top = m + lay.strip_h
    c.line(m, strip_top, W - m, strip_top, THICK)
    y = strip_top - 3 - t_note
    for text, bold in lines:
        c.text(m + 3, y, text, t_note, bold=bold)
        y -= line_h

    # ---- views
    transforms: dict[str, Callable[[float, float], tuple[float, float]]] = {}
    for name, v in views.items():
        if name not in lay.cells:
            continue
        x0, y0, x1, y1 = lay.cells[name]
        k = (lay.iso_scale or s) if name == "iso" else s
        (bx0, by0), (bx1, by1) = v["bbox"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        vcx, vcy = (bx0 + bx1) / 2, (by0 + by1) / 2

        def tf(u: float, w: float, cx=cx, cy=cy, vcx=vcx, vcy=vcy, k=k) -> tuple[float, float]:
            return cx + (u - vcx) * k, cy + (w - vcy) * k

        transforms[name] = tf
        for pl in ([] if concept else v.get("hidden", [])):
            c.polyline([tf(*p) for p in pl], HIDDEN)
        for pl in v.get("smooth", []):
            c.polyline([tf(*p) for p in pl], THIN)
        for pl in v.get("visible", []):
            c.polyline([tf(*p) for p in pl], THICK)
        label = VIEW_LABELS[name] + (f" ({scale_label(k)})" if name == "iso" and k != s else "")
        below = t_dim * 1.8 + t_dim + 4 if name == "plan" else 0
        c.text(cx, y0 - below - 3 - t_lab, label, t_lab, "middle")

    # ---- dimensions
    d = Dims(c, t_dim)
    gap = t_dim * 1.8
    (pbx0, pby0), (pbx1, pby1) = views["plan"]["bbox"]
    tp = transforms["plan"]
    x_lo, y_lo = tp(pbx0, pby0)
    x_hi, y_hi = tp(pbx1, pby1)
    wtxt, dtxt, htxt = _overall_texts(spec, measure, views)
    d.horizontal(x_lo, x_hi, y_lo, y_lo - gap, wtxt)
    d.vertical(y_lo, y_hi, x_lo, x_lo - gap, dtxt)
    ox, oy = tp(0.0, 0.0) if spec else tp((pbx0 + pbx1) / 2, (pby0 + pby1) / 2)
    c.line(x_lo - 4, oy, x_hi + 4, oy, CENTRE)
    c.line(ox, y_lo - 4, ox, y_hi + 4, CENTRE)
    (fbx0, fby0), (fbx1, fby1) = views["front"]["bbox"]
    tfr = transforms["front"]
    fx_hi, fy_lo = tfr(fbx1, fby0)
    _, fy_hi = tfr(fbx1, fby1)
    d.vertical(fy_lo, fy_hi, fx_hi, fx_hi + gap, htxt)
    if spec:
        k = 0
        for f in spec.features:
            if f.pattern.get("type") != "rect":
                continue
            k += 1
            xs = sorted({x for x, _ in f.positions})
            ys = sorted({y for _, y in f.positions})
            hx0, hy = tp(xs[0], ys[-1])
            hx1, _ = tp(xs[-1], ys[-1])
            d.horizontal(hx0, hx1, hy, y_hi + gap * k - t_dim * 0.6, _ptext(f.pattern["dx"]))
            vx, vy0 = tp(xs[-1], ys[0])
            _, vy1 = tp(xs[-1], ys[-1])
            d.vertical(vy0, vy1, vx, x_hi + gap * k, _ptext(f.pattern["dy"]))

    # ---- feature tags on the plan: leader from the top-right-most instance, pointing away from the centre
    pcx, pcy = (pbx0 + pbx1) / 2, (pby0 + pby1) / 2
    if spec:
        for f in spec.features:  # pitch circles of circular patterns
            if f.pattern.get("type") == "circle":
                r_pcd = f.pattern["diameter"].value / 2
                for cx0, cy0 in _pattern_centres(f):
                    c.circle(*tp(cx0, cy0), r_pcd * s, CENTRE)
    used: dict[tuple[float, float], int] = {}
    for r in rows:
        if not r.positions:
            continue
        px, py = max(r.positions, key=lambda p: (p[0] + p[1], p[0]))
        sx, sy = tp(px, py)
        key = (round(px, 1), round(py, 1))
        nth = used.get(key, 0)
        used[key] = nth + 1
        if math.hypot(px - pcx, py - pcy) > 0.5:
            ang = math.atan2(py - pcy, px - pcx) + math.radians(40) * nth
        else:  # at the centre: fan the tags out so they do not sit on top of each other
            ang = math.radians(35 + 55 * nth)
        ux, uy = math.cos(ang), math.sin(ang)
        hx, hy = r.half
        if abs(hx - hy) < 1e-9:
            rr = hx * s
        else:  # rectangle: distance from the centre to its edge along the leader
            rr = min(hx / abs(ux) if abs(ux) > 1e-9 else math.inf, hy / abs(uy) if abs(uy) > 1e-9 else math.inf) * s
        tag_r = t_tag * 0.75
        start = (sx + ux * rr, sy + uy * rr)
        end = (sx + ux * (rr + 8 + tag_r), sy + uy * (rr + 8 + tag_r))
        c.line(start[0], start[1], end[0] - ux * tag_r, end[1] - uy * tag_r, THIN)
        c.arrow(start, (start[0] + ux, start[1] + uy), 2.0, 0.8)
        c.circle(end[0], end[1], tag_r, Style(0.3, (), "#000000", "#ffffff"))
        c.text(end[0], end[1] - t_tag * 0.35, r.tag, t_tag * 0.7, "middle")

    if concept:
        _concept_block(c, W - m - tb_w, m, tb_w, spec, title, scale_label(s), date)
    else:
        _title_block(c, W - m - tb_w, m, tb_w, spec, title, scale_label(s), date, source_name, t_note, t_lab)
    return c


def _pattern_centres(f: Feature) -> list[tuple[float, float]]:
    n = int(f.pattern.get("count", 1)) or 1
    pts = f.positions
    return [(sum(x for x, _ in pts[i:i + n]) / n, sum(y for _, y in pts[i:i + n]) / n) for i in range(0, len(pts), n)]


def _overall_texts(spec: PartSpec | None, measure: dict[str, Any] | None, views: dict[str, Any]) -> tuple[str, str, str]:
    if spec:
        b = spec.base
        (lo, hi) = spec.expected_bbox()
        if b.type == "plate":
            w, dd = _ptext(b.params["width"]), _ptext(b.params["depth"])
        elif b.type == "cylinder":
            w = dd = "Ø" + _ptext(b.params["diameter"])
        else:  # an outline or a turned profile: overall sizes come from the shape
            star = "" if _plain.get() or not any(p.needs_confirm for _, p in b.all_params()) else "*"
            w, dd = fmt(hi[0] - lo[0]) + star, fmt(hi[1] - lo[1]) + star
        if b.type == "revolve":
            star = "" if _plain.get() or not any(p.needs_confirm for _, p in b.all_params()) else "*"
            return w, dd, fmt(hi[2] - lo[2]) + star
        h_param = b.params["thickness" if b.type in ("plate", "profile") else "height"]
        if abs((hi[2] - lo[2]) - h_param.value) < 1e-9:
            htxt = _ptext(h_param)
        else:  # bosses add to the height
            bosses = [f for f in spec.features if f.type in ("boss", "pad")]
            star = h_param.needs_confirm or any(f.params["height"].needs_confirm for f in bosses)
            htxt = fmt(hi[2] - lo[2]) + ("*" if star and not _plain.get() else "")
        return w, dd, htxt
    bb = (measure or {}).get("bbox") or [[0, 0, 0], [0, 0, 0]]
    return tuple(fmt(bb[1][i] - bb[0][i]) for i in range(3))  # type: ignore[return-value]


def _notes(spec: PartSpec | None) -> list[str]:
    out = ["Dimensions in mm. Coordinates from the centre lines on the plan."]
    if spec is None:
        out.append("Drawn from a solid without a spec: no provenance; check every size before use.")
        return out
    out.append(f"General tolerance ±0.2 unless stated ({spec.process}).")
    pr = spec.print or {}
    if pr.get("orientation"):
        out.append(f"Print orientation: {pr['orientation']}.")
    keys = ("layer_height", "walls", "infill", "supports")
    extras = [f"{k.replace('_', ' ')} {pr[k]}" for k in keys if pr.get(k) not in (None, "")]
    if extras:
        out.append("Print settings: " + ", ".join(extras) + ".")
    out += spec.notes
    return out


def _measured_rows(measure: dict[str, Any]) -> list[TableRow]:
    groups: dict[float, list[tuple[float, float]]] = {}
    for cyl in measure.get("cylinders", []):
        full = 2 * math.pi * cyl["radius"] * max(cyl["zmax"] - cyl["zmin"], 1e-9)
        # whole bores only: corner fillets and pocket corners are partial cylinders
        if cyl.get("vertical") and cyl.get("area", 0.0) >= 0.9 * full:
            groups.setdefault(round(cyl["radius"] * 2, 2), []).append((cyl["x"], cyl["y"]))
    rows = []
    for i, (dia, pts) in enumerate(sorted(groups.items())):
        q = f"{len(pts)}× " if len(pts) > 1 else ""
        where = ", ".join(f"({fmt(x)}, {fmt(y)})" for x, y in pts[:6])
        rows.append(TableRow(chr(ord("A") + i), f"{q}Ø{fmt(dia)} cylindrical face at {where}", False, pts, (dia / 2, dia / 2)))
    return rows


def _title_block_height(t_val: float, t_title: float) -> float:
    cap = 2.5
    return (t_title + cap + 6) + 3 * (cap + t_val + 5)


def _fit(text: str, size: float, width: float, bold: bool = False) -> float:
    w = text_width(text, size, bold)
    return size if w <= width else size * width / w


def _title_block(c: Canvas, x: float, y: float, w: float, spec: PartSpec | None, title: str, scale: str,
                 date: str | None, source_name: str, t_val: float, t_title: float) -> None:
    cap = 2.5
    h = _title_block_height(t_val, t_title)
    c.rect(x, y, w, h, THICK)
    date = date or _dt.date.today().isoformat()
    rows: list[list[tuple[str, str]]] = [
        [("PART NO / JOB", (spec.part_number or spec.job or "-") if spec else source_name),
         ("MATERIAL", f"{spec.material} ({spec.process})" if spec else "-")],
        [("SCALE", scale), ("PROJECTION", "FIRST ANGLE"), ("UNITS", "mm"), ("SHEET", "1 / 1")],
        [("STATUS", "AI DRAFT - NOT APPROVED"), ("DATE", date), ("DRAWN", "cad-egd")],
    ]
    row_h = cap + t_val + 5
    yy = y + h
    c.text(x + 2, yy - cap - 1, "TITLE", cap, colour=GREY)
    c.text(x + 2, yy - cap - 3 - t_title, title, _fit(title, t_title, w - 4, True), bold=True)
    yy -= t_title + cap + 6
    c.line(x, yy, x + w, yy, THIN)
    widths = {0: [0.5, 0.5], 1: [0.22, 0.38, 0.18, 0.22], 2: [0.5, 0.3, 0.2]}
    for ri, r in enumerate(rows):
        cx = x
        for i, (k, v) in enumerate(r):
            cw = w * widths[ri][i]
            c.text(cx + 2, yy - cap - 1, k, cap, colour=GREY)
            bold = k == "STATUS"
            size = _fit(v, t_val, cw - 4 - (14 if k == "PROJECTION" else 0), bold)
            c.text(cx + 2, yy - cap - 3 - size, v, size, colour="#b00000" if bold else "#000000", bold=bold)
            if k == "PROJECTION":  # first-angle symbol: cone seen from the side, end view on its right
                sx, sy = cx + cw - 15, yy - row_h + 1.5
                c.polyline([(sx, sy + 1.2), (sx + 6, sy + 0.2), (sx + 6, sy + 5.8), (sx, sy + 4.8)], THIN, closed=True)
                c.circle(sx + 10.5, sy + 3, 2.8, THIN)
                c.circle(sx + 10.5, sy + 3, 1.6, THIN)
            if i:
                c.line(cx, yy, cx, yy - row_h, THIN)
            cx += cw
        yy -= row_h
        if ri < len(rows) - 1:
            c.line(x, yy, x + w, yy, THIN)


# ------------------------------------------------------------------------------------------- entry point
def drawing(spec: PartSpec | None, solid: str | Path, out_dir: str | Path, stem: str, profile: str = "report-a4",
            sheet: str | None = None, python: str | Path | None = None, date: str | None = None) -> dict[str, str]:
    """Project ``solid`` and write ``<stem>-drawing.svg/.pdf`` (the engineering sheet) and
    ``<stem>-concept.svg/.pdf`` (the customer's proof-of-concept sheet) into ``out_dir``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    reply = project(solid, python=python)
    measure = None
    if spec is None:
        measure = runtime.run("measure", {"path": str(Path(solid).resolve())}, python=python)["measure"]
    c = make_sheet(reply["views"], spec, measure, profile, sheet, date=date, source_name=Path(solid).name,
                   title=spec.name if spec else Path(solid).stem)
    svg, pdf = out / f"{stem}-drawing.svg", out / f"{stem}-drawing.pdf"
    c.save(svg, pdf)
    cc = make_sheet(reply["views"], spec, measure, profile, sheet, date=date, source_name=Path(solid).name,
                    title=spec.name if spec else Path(solid).stem, concept=True)
    csvg, cpdf = out / f"{stem}-concept.svg", out / f"{stem}-concept.pdf"
    cc.save(csvg, cpdf)
    return {"drawing_svg": str(svg), "drawing_pdf": str(pdf), "concept_svg": str(csvg), "concept_pdf": str(cpdf)}
