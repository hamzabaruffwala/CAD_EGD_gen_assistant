"""Minimal STL reading (binary and ASCII) into an indexed mesh, standard library only."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Mesh:
    vertices: list[tuple[float, float, float]]
    faces: list[tuple[int, int, int]]

    def bounds(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        xs, ys, zs = zip(*self.vertices, strict=True)
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    def translated(self, dx: float, dy: float, dz: float) -> Mesh:
        return Mesh([(x + dx, y + dy, z + dz) for x, y, z in self.vertices], list(self.faces))

    def volume(self) -> float:
        """Signed volume (positive for an outward-facing closed mesh), mm^3."""
        v = self.vertices
        total = 0.0
        for a, b, c in self.faces:
            (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = v[a], v[b], v[c]
            total += x1 * (y2 * z3 - y3 * z2) - x2 * (y1 * z3 - y3 * z1) + x3 * (y1 * z2 - y2 * z1)
        return total / 6.0


def _index(tris: list[tuple[tuple[float, float, float], ...]]) -> Mesh:
    lookup: dict[tuple[float, float, float], int] = {}
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    for tri in tris:
        idx = []
        for p in tri:
            key = (round(p[0], 5), round(p[1], 5), round(p[2], 5))
            i = lookup.get(key)
            if i is None:
                i = lookup[key] = len(verts)
                verts.append(key)
            idx.append(i)
        if len(set(idx)) == 3:  # drop degenerate facets
            faces.append((idx[0], idx[1], idx[2]))
    if not faces:
        raise ValueError("STL has no triangles")
    return Mesh(verts, faces)


def read_stl(path: str | Path) -> Mesh:
    data = Path(path).read_bytes()
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        if len(data) == 84 + 50 * n:
            tris = []
            for k in range(n):
                f = struct.unpack_from("<12f", data, 84 + 50 * k)
                tris.append((f[3:6], f[6:9], f[9:12]))
            return _index(tris)
    text = data.decode("ascii", errors="replace")
    if "facet" not in text:
        raise ValueError(f"{path}: not an STL file")
    pts = [tuple(float(v) for v in line.split()[1:4]) for line in text.splitlines() if line.strip().startswith("vertex")]
    if len(pts) % 3:
        raise ValueError(f"{path}: ASCII STL vertex count is not a multiple of 3")
    return _index([tuple(pts[i:i + 3]) for i in range(0, len(pts), 3)])  # type: ignore[misc]


def write_ascii_stl(path: str | Path, mesh: Mesh, name: str = "part") -> None:
    """Write an ASCII STL (used by tests and for quick fixtures)."""
    v = mesh.vertices
    lines = [f"solid {name}"]
    for a, b, c in mesh.faces:
        lines += ["  facet normal 0 0 0", "    outer loop"] + [f"      vertex {v[i][0]} {v[i][1]} {v[i][2]}" for i in (a, b, c)]
        lines += ["    endloop", "  endfacet"]
    lines.append(f"endsolid {name}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="ascii")


def box(w: float, d: float, h: float, x0: float = 0.0, y0: float = 0.0, z0: float = 0.0) -> Mesh:
    """A closed box mesh (outward normals), handy for tests and fit coupons."""
    vs = [(x0 + x, y0 + y, z0 + z) for z in (0, h) for y in (0, d) for x in (0, w)]
    fs = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6),
          (1, 3, 5), (3, 7, 5)]
    return Mesh(vs, fs)
