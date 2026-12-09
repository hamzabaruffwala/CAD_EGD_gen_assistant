"""A small vector canvas for drawing sheets, written out as SVG and as PDF with no third-party libraries.

Coordinates are millimetres on the sheet with the origin at the bottom-left corner (as on a drawing and in
PDF). Text uses Helvetica (PDF base font, WinAnsi encoding) / Arial in SVG, so both outputs match without
embedding fonts. Characters outside Windows-1252 are replaced by "?" in the PDF.
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

PT_PER_MM = 72 / 25.4

# Helvetica advance widths (1/1000 em) for WinAnsi 32..126, from the standard AFM metrics
_HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556,
         556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667,
         556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556,
         556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722,
         500, 500, 500, 334, 260, 334, 584]
_HELV_EXTRA = {"Ø": 778, "ø": 611, "×": 584, "°": 400, "±": 584, "–": 556, "—": 1000, "·": 278, "µ": 556, "²": 333, "³": 333}


CAP = 0.718  # Helvetica cap height in em; ``size`` everywhere is the cap height on the sheet, as on drawings


def text_width(s: str, size: float, bold: bool = False) -> float:
    """Rendered width of ``s`` at cap height ``size`` (mm), from Helvetica metrics (bold ~6% wider)."""
    total = 0
    for ch in s:
        o = ord(ch)
        total += _HELV[o - 32] if 32 <= o <= 126 else _HELV_EXTRA.get(ch, 600)
    return total / 1000 * size / CAP * (1.06 if bold else 1.0)


@dataclass
class Style:
    width: float = 0.35  # line width, mm
    dash: tuple[float, ...] = ()
    colour: str = "#000000"
    fill: str | None = None


THICK = Style(0.5)
THIN = Style(0.25)
HIDDEN = Style(0.25, (2.0, 1.0))
CENTRE = Style(0.18, (6.0, 1.5, 1.0, 1.5))


@dataclass
class _Item:
    kind: str
    data: tuple
    style: Style = field(default_factory=Style)


class Canvas:
    def __init__(self, width: float, height: float, title: str = ""):
        self.width, self.height, self.title = width, height, title
        self.items: list[_Item] = []

    # ---- primitives
    def polyline(self, pts: list[tuple[float, float]], style: Style = THIN, closed: bool = False) -> None:
        if len(pts) >= 2:
            self.items.append(_Item("poly", (tuple(map(tuple, pts)), closed), style))

    def line(self, x1: float, y1: float, x2: float, y2: float, style: Style = THIN) -> None:
        self.polyline([(x1, y1), (x2, y2)], style)

    def rect(self, x: float, y: float, w: float, h: float, style: Style = THIN) -> None:
        self.polyline([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], style, closed=True)

    def circle(self, cx: float, cy: float, r: float, style: Style = THIN) -> None:
        self.items.append(_Item("circle", (cx, cy, r), style))

    def polygon(self, pts: list[tuple[float, float]], colour: str = "#000000") -> None:
        self.items.append(_Item("poly", (tuple(map(tuple, pts)), True), Style(0.1, (), colour, colour)))

    def text(self, x: float, y: float, s: str, size: float, anchor: str = "start", rotate: float = 0.0,
             colour: str = "#000000", bold: bool = False) -> None:
        """Text with its baseline at y; anchor start|middle|end; rotate in degrees counter-clockwise."""
        self.items.append(_Item("text", (x, y, s, size, anchor, rotate, bold), Style(0, (), colour)))

    def arrow(self, tip: tuple[float, float], frm: tuple[float, float], length: float = 3.0, width: float = 1.0) -> None:
        dx, dy = tip[0] - frm[0], tip[1] - frm[1]
        n = math.hypot(dx, dy) or 1.0
        ux, uy = dx / n, dy / n
        bx, by = tip[0] - ux * length, tip[1] - uy * length
        self.polygon([tip, (bx - uy * width / 2, by + ux * width / 2), (bx + uy * width / 2, by - ux * width / 2)])

    # ---- output
    def to_svg(self) -> str:
        H = self.height
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width:g}mm" height="{H:g}mm" '
               f'viewBox="0 0 {self.width:g} {H:g}">']
        if self.title:
            out.append(f"<title>{escape(self.title)}</title>")
        out.append(f'<rect width="{self.width:g}" height="{H:g}" fill="#ffffff"/>')
        for it in self.items:
            st = it.style
            if it.kind == "text":
                x, y, s, size, anchor, rot, bold = it.data
                tr = f' transform="rotate({-rot:g} {x:.3f} {H - y:.3f})"' if rot else ""
                weight = ' font-weight="bold"' if bold else ""
                out.append(f'<text xml:space="preserve" x="{x:.3f}" y="{H - y:.3f}" font-family="Arial, Helvetica, sans-serif" '
                           f'font-size="{size / CAP:.3f}" text-anchor="{anchor}" fill="{st.colour}"{weight}{tr}>'
                           f'{escape(s)}</text>')
                continue
            attrs = (f'fill="{st.fill or "none"}" stroke="{st.colour}" stroke-width="{st.width:g}" '
                     'stroke-linecap="round" stroke-linejoin="round"')
            if st.dash:
                attrs += f' stroke-dasharray="{" ".join(f"{d:g}" for d in st.dash)}"'
            if it.kind == "circle":
                cx, cy, r = it.data
                out.append(f'<circle cx="{cx:.3f}" cy="{H - cy:.3f}" r="{r:.3f}" {attrs}/>')
            else:
                pts, closed = it.data
                p = " ".join(f"{x:.3f},{H - y:.3f}" for x, y in pts)
                out.append(f'<{"polygon" if closed else "polyline"} points="{p}" {attrs}/>')
        out.append("</svg>")
        return "\n".join(out) + "\n"

    def to_pdf(self) -> bytes:
        k = PT_PER_MM
        ops: list[str] = []
        for it in self.items:
            st = it.style
            r, g, b = (int(st.colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
            if it.kind == "text":
                x, y, s, size, anchor, rot, bold = it.data
                w = text_width(s, size, bold)
                dx = {"start": 0.0, "middle": -w / 2, "end": -w}[anchor]
                fs = size / CAP * k
                c, sn = math.cos(math.radians(rot)), math.sin(math.radians(rot))
                tx, ty = (x + dx * c) * k, (y + dx * sn) * k
                ops.append(f"BT {r:.3f} {g:.3f} {b:.3f} rg /{'F2' if bold else 'F1'} {fs:.2f} Tf "
                           f"{c:.5f} {sn:.5f} {-sn:.5f} {c:.5f} {tx:.2f} {ty:.2f} Tm ({_pdf_str(s)}) Tj ET")
                continue
            ops.append(f"{r:.3f} {g:.3f} {b:.3f} RG {st.width * k:.2f} w 1 J 1 j")
            ops.append(f"[{' '.join(f'{d * k:.2f}' for d in st.dash)}] 0 d")
            if st.fill:
                fr, fg, fb = (int(st.fill[i:i + 2], 16) / 255 for i in (1, 3, 5))
                ops.append(f"{fr:.3f} {fg:.3f} {fb:.3f} rg")
            if it.kind == "circle":
                cx, cy, rad = (v * k for v in it.data)
                m = 0.5523 * rad
                ops.append(f"{cx + rad:.2f} {cy:.2f} m "
                           f"{cx + rad:.2f} {cy + m:.2f} {cx + m:.2f} {cy + rad:.2f} {cx:.2f} {cy + rad:.2f} c "
                           f"{cx - m:.2f} {cy + rad:.2f} {cx - rad:.2f} {cy + m:.2f} {cx - rad:.2f} {cy:.2f} c "
                           f"{cx - rad:.2f} {cy - m:.2f} {cx - m:.2f} {cy - rad:.2f} {cx:.2f} {cy - rad:.2f} c "
                           f"{cx + m:.2f} {cy - rad:.2f} {cx + rad:.2f} {cy - m:.2f} {cx + rad:.2f} {cy:.2f} c "
                           + ("b" if st.fill else "s"))
            else:
                pts, closed = it.data
                path = f"{pts[0][0] * k:.2f} {pts[0][1] * k:.2f} m " + " ".join(f"{x * k:.2f} {y * k:.2f} l" for x, y in pts[1:])
                ops.append(path + (" b" if st.fill else (" s" if closed else " S")))
        content = zlib.compress("\n".join(ops).encode("latin-1"))
        W, H = self.width * k, self.height * k
        objs = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {W:.2f} {H:.2f}] /Contents 4 0 R "
             "/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>").encode(),
            f"<< /Length {len(content)} /Filter /FlateDecode >>\nstream\n".encode() + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
            f"<< /Title ({_pdf_str(self.title)}) /Producer (cad-egd) >>".encode("latin-1"),
        ]
        buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, o in enumerate(objs, start=1):
            offsets.append(len(buf))
            buf += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
        xref = len(buf)
        buf += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
        buf += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
        buf += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info {len(objs)} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(buf)

    def save(self, svg: str | Path | None = None, pdf: str | Path | None = None) -> None:
        if svg:
            Path(svg).write_text(self.to_svg(), encoding="utf-8")
        if pdf:
            Path(pdf).write_bytes(self.to_pdf())


def _pdf_str(s: str) -> str:
    raw = s.encode("cp1252", errors="replace").decode("latin-1")
    return raw.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
