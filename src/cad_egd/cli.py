"""Command-line entry point: ``cad-egd``.

    cad-egd check   cad-egd.yaml                 validate the project file
    cad-egd props   cad-egd.yaml [--apply]       compare/write part names and materials
    cad-egd bom     cad-egd.yaml F-001           print the BOM a drawing would carry
    cad-egd inspect cad-egd.yaml "Frame.asm"     list an assembly's parts and overall size

    cad-egd part build   SPEC --out DIR          part spec -> STEP + STL + FCStd (FreeCAD)
    cad-egd part drawing SPEC|STEP --out DIR     single-part drawing sheet -> SVG + PDF
    cad-egd part check   SPEC STEP               re-measure a solid against its spec

``props`` is a dry run unless ``--apply`` is given, so nothing in your CAD files changes by accident.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .adapters import get_adapter
from .config.project import OUTPUT_PROFILES, ConfigError, Project, load_project
from .core.adapter import CadError
from .core.bom import build_bom
from .core.partspec import SpecError, load_spec


def _project(path: str) -> Project:
    return load_project(path)


def cmd_check(args: argparse.Namespace) -> int:
    p = _project(args.project)
    hand = sum(d.build == "hand" for d in p.drawings)
    print(f"{p.name}: {len(p.parts)} parts, {len(p.drawings)} drawings ({hand} hand-edited), "
          f"{sum(len(v) for v in p.fasteners.values())} fastener rows, cad={p.cad}, profile={p.profile}")
    missing = [pt.file for pt in p.parts if p.cad == "fake" and not (p.models / (pt.file + ".yaml")).exists()]
    for m in missing:
        print(f"  note: no fake part file for {m}")
    return 0


def cmd_props(args: argparse.Namespace) -> int:
    p = _project(args.project)
    total = 0
    with get_adapter(p) as cad:
        for part in p.parts:
            changes = cad.write_part_props(p.models / part.file, part.props, dry_run=not args.apply)
            for field_name, (old, new) in changes.items():
                total += 1
                print(f"{part.file}: {field_name}: {old!r} -> {new!r}")
    verb = "written" if args.apply else "would change (dry run; add --apply to write)"
    print(f"{total} propert{'y' if total == 1 else 'ies'} {verb}")
    return 0


def cmd_bom(args: argparse.Namespace) -> int:
    p = _project(args.project)
    d = next((d for d in p.drawings if d.num == args.drawing), None)
    if d is None:
        print(f"no drawing '{args.drawing}' in {args.project}", file=sys.stderr)
        return 2
    with get_adapter(p) as cad:
        asm = cad.read_assembly(p.models / d.source)
    rows = build_bom(asm, p.props_by_leaf(), p.fasteners.get(d.num, []))
    w = max([len(r.name) for r in rows] + [9])
    m = max([len(r.material) for r in rows] + [8])
    print(f"{'Item':>4}  {'Part name':<{w}}  {'Material':<{m}}  Qty")
    for r in rows:
        print(f"{r.item:>4}  {r.name:<{w}}  {r.material:<{m}}  {r.qty}")
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    p = _project(args.project)
    with get_adapter(p) as cad:
        asm = cad.read_assembly(p.models / args.assembly)
    for occ in asm.walk():
        tag = " (reference)" if occ.reference_only else ""
        print(f"{occ.leaf}{tag}")
    box = asm.bbox()
    if box:
        s = box.size
        print(f"overall size (excluding reference parts): {s.x * 1000:.0f} x {s.y * 1000:.0f} x {s.z * 1000:.0f} mm")
    return 0


def cmd_part_build(args: argparse.Namespace) -> int:
    from .partgen import freecad_build as fb

    spec = load_spec(args.spec)
    for w in spec.warnings:
        print(f"warning: {w}")
    r = fb.build(spec, args.out, stem=args.stem, python=args.freecad)
    m = r["measure"]
    (lo, hi) = m["bbox"]
    print(f"{spec.name}: {hi[0] - lo[0]:.2f} x {hi[1] - lo[1]:.2f} x {hi[2] - lo[2]:.2f} mm, "
          f"volume {m['volume'] / 1000:.2f} cm3, {m['solids']} solid, valid={m['valid']} (FreeCAD {r.get('freecad_version')})")
    for k, v in r["files"].items():
        print(f"  {k}: {v}")
    n = len(spec.assumptions())
    if n:
        print(f"  {n} assumed dim(s) to confirm: " + ", ".join(a["name"] for a in spec.assumptions()))
    return 0


def _solid_for(spec_path: Path, out: Path, stem: str, python: str | None) -> Path:
    from .partgen import freecad_build as fb

    step = out / f"{stem}.step"
    if not step.exists():
        fb.build(load_spec(spec_path), out, stem=stem, python=python)
    return step


def cmd_part_drawing(args: argparse.Namespace) -> int:
    from .drawing import techdraw_part as tp
    from .partgen.freecad_build import stem_for

    src = Path(args.source)
    out = Path(args.out)
    if src.suffix.lower() in {".yaml", ".yml", ".json"}:
        spec = load_spec(src)
        stem = args.stem or stem_for(spec)
        solid = Path(args.step) if args.step else _solid_for(src, out, stem, args.freecad)
    else:
        spec, solid, stem = None, src, args.stem or src.stem
    files = tp.drawing(spec, solid, out, stem, profile=args.profile, sheet=args.sheet, python=args.freecad)
    for k, v in files.items():
        print(f"{k}: {v}")
    return 0


def cmd_part_check(args: argparse.Namespace) -> int:
    from .partgen import freecad_build as fb

    spec = load_spec(args.spec)
    res = fb.check(spec, args.solid, tol=args.tol, python=args.freecad)
    if args.json:
        print(json.dumps(res.as_dict(), indent=2))
    else:
        for i in res.items:
            print(f"{'ok  ' if i.ok else 'FAIL'}  {i.what}: expected {i.expected}, measured {i.measured}")
        print("PASS" if res.passed else "FAIL")
    return 0 if res.passed else 3


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cad-egd", description="CAD EGD Gen Assistant: engineering drawing sets from CAD models")
    ap.add_argument("--version", action="version", version=f"cad-egd-gen-assistant {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check", help="validate a project file")
    s.add_argument("project")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("props", help="compare or write part properties")
    s.add_argument("project")
    s.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    s.set_defaults(fn=cmd_props)
    s = sub.add_parser("bom", help="print a drawing's bill of materials")
    s.add_argument("project")
    s.add_argument("drawing")
    s.set_defaults(fn=cmd_bom)
    s = sub.add_parser("inspect", help="list an assembly's parts")
    s.add_argument("project")
    s.add_argument("assembly")
    s.set_defaults(fn=cmd_inspect)

    part = sub.add_parser("part", help="print parts from a part spec (FreeCAD)").add_subparsers(dest="part_cmd", required=True)

    def fc(p: argparse.ArgumentParser) -> None:
        p.add_argument("--freecad", help="FreeCAD's python.exe (default: $CAD_EGD_FREECAD_PYTHON or auto-detect)")

    s = part.add_parser("build", help="spec -> STEP + STL + FCStd")
    s.add_argument("spec")
    s.add_argument("--out", required=True)
    s.add_argument("--stem", help="output file name stem (default: part_number or name)")
    fc(s)
    s.set_defaults(fn=cmd_part_build)
    s = part.add_parser("drawing", help="single-part drawing sheet (SVG + PDF) from a spec or a STEP file")
    s.add_argument("source", help="part spec (.yaml/.json) or solid (.step/.FCStd)")
    s.add_argument("--out", required=True)
    s.add_argument("--step", help="with a spec: use this solid instead of building one")
    s.add_argument("--stem")
    s.add_argument("--profile", default="report-a4", choices=sorted(OUTPUT_PROFILES))
    s.add_argument("--sheet", choices=["A4", "A3", "A2"], help="default: A3, or A2 if 1:1 does not fit")
    fc(s)
    s.set_defaults(fn=cmd_part_drawing)
    s = part.add_parser("check", help="re-measure a solid against its spec (exit 3 on mismatch)")
    s.add_argument("spec")
    s.add_argument("solid")
    s.add_argument("--tol", type=float, default=0.05, help="mm (default 0.05)")
    s.add_argument("--json", action="store_true")
    fc(s)
    s.set_defaults(fn=cmd_part_check)

    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # Ø, ×, ° on a Windows console
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        return int(args.fn(args))
    except (ConfigError, CadError, SpecError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
