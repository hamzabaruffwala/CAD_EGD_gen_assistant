"""One AI-draft run: spec -> build -> drawing -> check -> (Creality project) -> report.json.

``run_draft`` never raises for a modelling failure: every stage's error is recorded and ``report.json`` is
always written, so the app can show what happened. Status ``draft_ready`` means that every file was
written and the solid matches the spec. It never means "approved".
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from ..core.partspec import PartSpec, SpecError, load_spec
from ..report import build_report, write_report
from . import freecad_build as fb


def creality_project(spec: PartSpec, stl: str | Path, out: str | Path, template: str | Path | None = None) -> Path:
    """Write ``<stem>.3mf`` for the spec's ``print.creality`` section (slot + process overrides)."""
    from ..printprep import creality3mf as c3

    cr = spec.print.get("creality") or {}
    cfg = c3.load_template(template)
    slot = int(cr["slot"]) if cr.get("slot") else c3.slot_for(cfg, spec.material)
    c3.check_material(cfg, slot, spec.material)
    proj = c3.Project([c3.PrintObject.from_stl(stl, slot, spec.name)], process=dict(cr.get("process") or {}), title=spec.name)
    c3.write_project(out, proj, template)
    return Path(out)


def run_draft(spec_path: str | Path, out_dir: str | Path, python: str | Path | None = None, profile: str = "report-a4",
              creality: bool = True, template: str | Path | None = None) -> tuple[dict[str, Any], Path]:
    from ..drawing import techdraw_part as tp

    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    files: dict[str, Any] = {}
    spec: PartSpec | None = None
    build = check = None
    src = Path(spec_path).resolve()
    try:
        spec = load_spec(src)
    except (SpecError, OSError) as exc:
        errors.append(f"spec: {exc}")
    if spec is not None:
        dst = out / src.name
        if dst != src:
            shutil.copyfile(src, dst)
        files["spec"] = dst
        stem = fb.stem_for(spec)
        try:
            build = fb.build(spec, out, stem=stem, python=python)
            files.update(build["files"])
        except Exception as exc:  # noqa: BLE001 - every failure goes into the report
            errors.append(f"build: {exc}")
        if build:
            try:
                files.update(tp.drawing(spec, files["step"], out, stem, profile=profile, python=python))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"drawing: {exc}")
            try:
                check = fb.check(spec, files["step"], python=python).as_dict()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"check: {exc}")
            if creality and (spec.print.get("creality") is not None):
                try:
                    files["creality_3mf"] = creality_project(spec, files["stl"], out / f"{stem}.3mf", template)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"creality project: {exc}")
    report = build_report(out, spec, files, build, check, errors)
    return report, write_report(out, report)
