"""Command-line entry point: ``cad-egd``.

    cad-egd check   cad-egd.yaml                 validate the project file
    cad-egd props   cad-egd.yaml [--apply]       compare/write part names and materials
    cad-egd bom     cad-egd.yaml F-001           print the BOM a drawing would carry
    cad-egd inspect cad-egd.yaml "Frame.asm"     list an assembly's parts and overall size

    cad-egd part build   SPEC --out DIR          part spec -> STEP + STL + FCStd (FreeCAD)
    cad-egd part drawing SPEC|STEP --out DIR     single-part drawing sheet -> SVG + PDF
    cad-egd part check   SPEC STEP               re-measure a solid against its spec
    cad-egd part draft   SPEC --out DIR          all of the above + Creality project + report.json (AI drafts)
    cad-egd part handoff --out DIR --reason ...  report.json for a run that leaves the part to a person
    cad-egd part validate-report report.json     check a report against the cad-egd/report@1 contract
    cad-egd print project OUT.3mf A.stl@1+B.stl@4 C.stl [--flat] [--copies N] [--set key=value]   Creality Print project
    cad-egd print slots                          the template's filament slots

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


def cmd_part_draft(args: argparse.Namespace) -> int:
    from .partgen.draft import run_draft

    report, path = run_draft(args.spec, args.out, python=args.freecad, profile=args.profile, creality=not args.no_3mf)
    print(f"{report['status']}: {path}")
    print(f"confidence {report['confidence']['level']}; {len(report['assumptions'])} assumption(s); "
          f"{len(report['open_questions'])} open question(s)")
    for e in report["errors"]:
        print(f"error: {e}", file=sys.stderr)
    return {"draft_ready": 0, "check_failed": 3}.get(report["status"], 1)


def cmd_part_handoff(args: argparse.Namespace) -> int:
    from .report import handoff_report, write_report

    lib = []
    for item in args.library or []:
        bits = [b.strip() for b in item.split("|")]
        lib.append(dict(zip(("site", "query", "result", "url"), bits, strict=False)))
    Path(args.out).mkdir(parents=True, exist_ok=True)
    path = write_report(args.out, handoff_report(args.out, args.reason, args.question, lib, job=args.job or ""))
    print(f"needs_human: {path}")
    return 0


def cmd_validate_report(args: argparse.Namespace) -> int:
    from .report import validate_report

    p = Path(args.report)
    problems = validate_report(json.loads(p.read_text(encoding="utf-8")), base=p.parent)
    for pr in problems:
        print(f"invalid: {pr}")
    print("valid" if not problems else f"{len(problems)} problem(s)")
    return 0 if not problems else 1


def _object_arg(text: str):
    from .printprep import creality3mf as c3
    from .printprep.stl import read_stl

    name, _, rest = text.rpartition("=") if "=" in text and not text.startswith("=") else ("", "", text)
    parts = []
    for item in rest.split("+"):
        path, _, slot = item.rpartition("@") if "@" in item else (item, "", "1")
        parts.append(c3.Part(read_stl(path), int(slot), Path(path).stem))
    return c3.PrintObject(name or parts[0].name, parts)


def _lay_flat(obj):
    """Turn an object (all its parts together) a quarter turn so its thinnest side is its height: a flat
    part exported standing on its edge (common from Solid Edge) then lies on its largest face."""
    from .printprep import creality3mf as c3
    from .printprep.stl import Mesh

    bs = [p.mesh.bounds() for p in obj.parts]
    ext = [max(b[1][i] for b in bs) - min(b[0][i] for b in bs) for i in range(3)]
    axis = min(range(3), key=lambda i: (ext[i], -i))          # ties keep Z
    if axis == 2:
        return obj
    turn = (lambda x, y, z: (-z, y, x)) if axis == 0 else (lambda x, y, z: (x, -z, y))   # proper rotations
    return c3.PrintObject(obj.name, [c3.Part(Mesh([turn(*v) for v in p.mesh.vertices], list(p.mesh.faces)), p.extruder, p.name)
                                     for p in obj.parts], obj.position)


def cmd_print_project(args: argparse.Namespace) -> int:
    from .printprep import creality3mf as c3

    process = {}
    for kv in args.set or []:
        k, sep, v = kv.partition("=")
        if not sep:
            raise c3.ProjectError(f"--set expects key=value, got {kv!r}")
        process[k] = v
    objs = [_object_arg(o) for o in args.objects]
    if args.flat:
        objs = [_lay_flat(o) for o in objs]
    if (args.copies or 1) < 1:
        raise c3.ProjectError("--copies must be 1 or more")
    objs = [c3.PrintObject(o.name if args.copies in (None, 1) else f"{o.name} {n + 1}", o.parts)
            for n in range(args.copies or 1) for o in objs]
    proj = c3.Project(objs, process=process, title=args.title or "")
    c3.write_project(args.out, proj, args.template)
    print(f"wrote {args.out}: {len(proj.objects)} object(s), {sum(len(o.parts) for o in proj.objects)} part(s)")
    return 0


def cmd_print_slots(args: argparse.Namespace) -> int:
    from .printprep import creality3mf as c3

    cfg = c3.load_template(args.template)
    print(f"{cfg.get('printer_settings_id')} / {cfg.get('print_settings_id')}")
    for s in c3.slots(cfg):
        print(f"  slot {s['slot']}: {s['type']:<5} {s['colour']}  {s['preset']}")
    return 0


def _emit(res: dict, args: argparse.Namespace) -> None:
    """Print the JSON, and with --result also keep it in a file (the Solv3D app reads that)."""
    text = json.dumps(res, indent=2)
    print(text)
    if getattr(args, "result", None):
        Path(args.result).parent.mkdir(parents=True, exist_ok=True)
        Path(args.result).write_text(text + "\n", encoding="utf-8")


def cmd_print_settings(args: argparse.Namespace) -> int:
    from .printprep import creality3mf as c3

    process = {}
    for kv in args.set or []:
        k, sep, v = kv.partition("=")
        if not sep:
            raise c3.ProjectError(f"--set expects key=value, got {kv!r}")
        process[k] = v
    if process and not args.out:
        raise c3.ProjectError("--set needs --out (a new file, or the project itself with --replace)")
    cfg = c3.project_settings(args.project)
    keys = args.get or [k for k in c3.COMMON if k in cfg]
    res: dict = {"project": str(Path(args.project).resolve()), "settings": {k: cfg.get(k) for k in keys}}
    if process:
        res["changed"] = c3.patch_settings(args.project, args.out, process, args.replace)
        res["out"] = str(Path(args.out).resolve())
    res["ok"] = True
    _emit(res, args)
    return 0


def cmd_se_export(args: argparse.Namespace) -> int:
    from .adapters.solidedge import session

    res = session.export(Path(args.part), Path(args.stl) if args.stl else None, Path(args.step) if args.step else None)
    print(json.dumps(res, indent=2))
    return 0


def cmd_se_drawing(args: argparse.Namespace) -> int:
    from .adapters.solidedge import session

    res = session.drawing(Path(args.part), Path(args.dft), Path(args.pdf) if args.pdf else None,
                          Path(args.template) if args.template else None, args.note or "", args.scale)
    res["ok"] = True
    _emit(res, args)
    return 0


def cmd_se_edit(args: argparse.Namespace) -> int:
    from .adapters.solidedge import session

    res = session.edit(Path(args.part), session.load_ops(Path(args.ops)), Path(args.out),
                       Path(args.stl) if args.stl else None, args.replace)
    _emit(res, args)
    return 0 if res["ok"] else 3


def cmd_se_inspect(args: argparse.Namespace) -> int:
    from .adapters.solidedge import session

    print(json.dumps(session.inspect(Path(args.part)), indent=2))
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
    s = part.add_parser("draft", help="build + drawing + check + Creality project + report.json (exit 3 if the check fails)")
    s.add_argument("spec")
    s.add_argument("--out", required=True, help="output folder, e.g. <job folder>/ai")
    s.add_argument("--profile", default="report-a4", choices=sorted(OUTPUT_PROFILES))
    s.add_argument("--no-3mf", action="store_true", help="skip the Creality project even if the spec asks for one")
    fc(s)
    s.set_defaults(fn=cmd_part_draft)
    s = part.add_parser("handoff", help="write a needs_human report.json instead of a model")
    s.add_argument("--out", required=True)
    s.add_argument("--reason", required=True)
    s.add_argument("--question", action="append", help="open question for the operator (repeatable)")
    s.add_argument("--library", action="append", metavar="SITE|QUERY|RESULT[|URL]", help="library search result (repeatable)")
    s.add_argument("--job")
    s.set_defaults(fn=cmd_part_handoff)
    s = part.add_parser("validate-report", help="check a report.json against the cad-egd/report@1 contract")
    s.add_argument("report")
    s.set_defaults(fn=cmd_validate_report)

    pr = sub.add_parser("print", help="print preparation (Creality Print projects)")
    pr = pr.add_subparsers(dest="print_cmd", required=True)
    s = pr.add_parser("project", help="write a Creality Print 7.3 project 3MF from STL files")
    s.add_argument("out", help="output .3mf")
    s.add_argument("objects", nargs="+", metavar="[NAME=]STL[@SLOT][+STL@SLOT...]",
                   help="one object per argument; join parts of one object with + (e.g. base.stl@4+letters.stl@1)")
    s.add_argument("--set", action="append", metavar="KEY=VALUE", help="process setting override (repeatable)")
    s.add_argument("--flat", action="store_true",
                   help="lay each object on its largest side (thinnest dimension up), e.g. a flat part exported standing up")
    s.add_argument("--copies", type=int, metavar="N",
                   help="put N of each object on the plate (laid out in rows that wrap; an error says how many fit)")
    s.add_argument("--title")
    s.add_argument("--template", help="project_settings JSON to start from (default: the packaged SPARKX i7 template)")
    s.set_defaults(fn=cmd_print_project)
    s = pr.add_parser("settings", help="show a project's process settings; with --set and --out, write a copy with them changed")
    s.add_argument("project")
    s.add_argument("--get", action="append", metavar="KEY", help="a setting to show (repeatable; default: the common ones)")
    s.add_argument("--set", action="append", metavar="KEY=VALUE", help="a setting to change (repeatable)")
    s.add_argument("--out", help="the changed copy (a new file, or the project itself with --replace)")
    s.add_argument("--replace", action="store_true", help="allow --out to be the project itself (the caller keeps the backup)")
    s.add_argument("--result", help="also write the JSON result to this file")
    s.set_defaults(fn=cmd_print_settings)
    s = pr.add_parser("slots", help="list the template's filament slots")
    s.add_argument("--template")
    s.set_defaults(fn=cmd_print_slots)

    se = sub.add_parser("se", help="Solid Edge in the background: export STL/STEP in mm, inspect a part").add_subparsers(
        dest="se_cmd", required=True)
    s = se.add_parser("export", help="export a .par/.asm/.psm to STL (always millimetres) and/or STEP; prints JSON")
    s.add_argument("part")
    s.add_argument("--stl", help="STL to write (its .log beside it says millimetres)")
    s.add_argument("--step", help="STEP to write")
    s.set_defaults(fn=cmd_se_export)
    s = se.add_parser("drawing", help="make a .dft from a part (views, scale, title, size note) or update an existing one; "
                                      "optional PDF")
    s.add_argument("part")
    s.add_argument("--dft", required=True, help="drawing to make, or to update when it exists")
    s.add_argument("--pdf", help="also export the sheet as PDF")
    s.add_argument("--template", help="draft template (default: Solid Edge's ISO Metric draft)")
    s.add_argument("--note", help="one more line for the note box")
    s.add_argument("--scale", help="a fixed scale such as 2:1 or 1:2 (default: the largest standard scale that fits)")
    s.add_argument("--result", help="also write the JSON result to this file")
    s.set_defaults(fn=cmd_se_drawing)
    s = se.add_parser("edit", help="apply cad-egd/se-edit@1 ops (holes with countersink/counterbore, rect/slot/outline cuts "
                                   "and pads, revolves, fillets, chamfers, patterns, mirror, opposite-hand copy, set_dimension, "
                                   "delete) to a copy of a part; exit 3 when an op failed")
    s.add_argument("part")
    s.add_argument("--ops", required=True, help="the ops JSON file")
    s.add_argument("--out", required=True, help="the edited part (a new file, or the part itself with --replace)")
    s.add_argument("--stl", help="also export the edited part as a mm STL")
    s.add_argument("--replace", action="store_true", help="allow --out to be the part itself (the caller keeps the backup)")
    s.add_argument("--result", help="also write the JSON result to this file")
    s.set_defaults(fn=cmd_se_edit)
    s = se.add_parser("inspect", help="features, named dimensions/variables, overall size and bounds of a part (JSON)")
    s.add_argument("part")
    s.set_defaults(fn=cmd_se_inspect)

    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # Ø, ×, ° on a Windows console
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        return int(args.fn(args))
    except (ConfigError, CadError, SpecError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
