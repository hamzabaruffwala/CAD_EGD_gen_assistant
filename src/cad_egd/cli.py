"""Command-line entry point: ``cad-egd``.

    cad-egd check   cad-egd.yaml                 validate the project file
    cad-egd props   cad-egd.yaml [--apply]       compare/write part names and materials
    cad-egd bom     cad-egd.yaml F-001           print the BOM a drawing would carry
    cad-egd inspect cad-egd.yaml "Frame.asm"     list an assembly's parts and overall size

``props`` is a dry run unless ``--apply`` is given, so nothing in your CAD files changes by accident.
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .adapters import get_adapter
from .config.project import ConfigError, Project, load_project
from .core.adapter import CadError
from .core.bom import build_bom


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
    args = ap.parse_args(argv)
    try:
        return int(args.fn(args))
    except (ConfigError, CadError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
