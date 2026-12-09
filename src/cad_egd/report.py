"""``report.json``: the machine-readable result of one AI draft (schema ``cad-egd/report@1``).

The Solv3D app reads this file from ``<job folder>/ai/report.json`` after a ``claude -p`` run, so the
shape is a contract: fields are only ever added. See ``docs/report-json.md`` for the full description.
``cad-egd part draft`` builds it deterministically from the spec, the build, the drawing and the check.
The AI never writes it by hand; it records library searches, confidence and open questions in the
spec's ``review`` section.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
from typing import Any

from . import __version__
from .core.partspec import CONFIDENCE, PartSpec

SCHEMA = "cad-egd/report@1"
STATUSES = ("draft_ready", "check_failed", "failed", "needs_human")

#: g/cm3, for a solid-mass upper bound (real prints are lighter: walls + infill)
DENSITY = {"PLA": 1.24, "PETG": 1.27, "ABS": 1.04, "ASA": 1.07, "TPU": 1.21, "PA": 1.14, "NYLON": 1.14, "PC": 1.20,
           "RESIN": 1.15}


def density_for(material: str) -> float | None:
    m = material.upper()
    for k, v in DENSITY.items():
        if k in m:
            return v
    return None


def confidence(spec: PartSpec | None, status: str) -> dict[str, Any]:
    """The requested confidence (``review.confidence``), capped by rules the app can rely on.

    * failed or check failed -> low
    * any assumed dimension, or any design-rule warning -> at most medium
    """
    requested = (spec.review.get("confidence") if spec else None) or "medium"
    level, reasons = requested, []

    def cap(to: str, why: str) -> None:
        nonlocal level
        if CONFIDENCE.index(level) > CONFIDENCE.index(to):
            level = to
        reasons.append(why)

    if status != "draft_ready":
        cap("low", f"status is {status}")
    if spec and spec.assumptions():
        cap("medium", f"{len(spec.assumptions())} assumed dimension(s) to confirm")
    if spec and spec.warnings:
        cap("medium", f"{len(spec.warnings)} design-rule warning(s)")
    return {"level": level, "requested": requested, "reasons": reasons}


def _rel(path: str | Path | None, base: Path) -> str | None:
    if not path:
        return None
    p = Path(path).resolve()
    try:
        return p.relative_to(base.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def build_report(out_dir: str | Path, spec: PartSpec | None, files: dict[str, Any], build: dict[str, Any] | None = None,
                 check: dict[str, Any] | None = None, errors: list[str] | None = None, now: str | None = None) -> dict[str, Any]:
    base = Path(out_dir)
    errors = list(errors or [])
    if errors or build is None:
        status = "failed"
    elif check is not None and not check.get("passed"):
        status = "check_failed"
    else:
        status = "draft_ready"
    measured: dict[str, Any] = {}
    if build:
        m = build["measure"]
        (lo, hi) = m["bbox"]
        measured = {"size_mm": [round(hi[i] - lo[i], 3) for i in range(3)], "volume_cm3": round(m["volume"] / 1000, 3),
                    "solids": m["solids"], "valid": m["valid"]}
        rho = density_for(spec.material) if spec else None
        if rho:
            measured["solid_mass_g"] = round(m["volume"] / 1000 * rho, 1)
    review = spec.review if spec else {}
    auto_q = [f"Confirm {a['name']} = {a['value']:g} ({a['source']})" for a in (spec.assumptions() if spec else [])]
    return {
        "schema": SCHEMA,
        "generated_at": now or _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat(),
        "tool": {"name": "cad-egd", "version": __version__, "engine": "freecad",
                 "engine_version": (build or {}).get("freecad_version")},
        "status": status,
        "job": spec.job if spec else "",
        "part": ({"name": spec.name, "part_number": spec.part_number, "material": spec.material, "process": spec.process,
                  "description": spec.description} if spec else {}),
        "files": {k: _rel(v, base) for k, v in files.items() if v},
        "measured": measured,
        "check": check or {"passed": False, "items": []},
        "dimensions": [d.as_dict() for d in spec.all_dims()] if spec else [],
        "assumptions": spec.assumptions() if spec else [],
        "warnings": list(spec.warnings) if spec else [],
        "library_search": list(review.get("library_search") or []),
        "confidence": confidence(spec, status),
        "open_questions": [str(q) for q in (review.get("open_questions") or [])] + auto_q,
        "print": dict(spec.print) if spec else {},
        "approval": {"required": True, "approved": False},
        "errors": errors,
    }


def handoff_report(out_dir: str | Path, reason: str, questions: list[str] | None = None,
                   library: list[dict[str, str]] | None = None, job: str = "", now: str | None = None) -> dict[str, Any]:
    """A report for a run that deliberately did not model anything (status ``needs_human``).

    For example, a library already has the part (the operator downloads it), the brief is too vague to start,
    or the shape is outside what the part spec can describe.
    """
    r = build_report(out_dir, None, {}, None, None, [], now)
    r.update(status="needs_human", job=job, handoff_reason=reason, library_search=list(library or []),
             open_questions=list(questions or []), confidence={"level": "low", "requested": "low", "reasons": [reason]})
    return r


def write_report(out_dir: str | Path, report: dict[str, Any]) -> Path:
    p = Path(out_dir) / "report.json"
    p.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


_REQUIRED = {"schema": str, "generated_at": str, "tool": dict, "status": str, "job": str, "part": dict, "files": dict,
             "measured": dict, "check": dict, "dimensions": list, "assumptions": list, "warnings": list,
             "library_search": list, "confidence": dict, "open_questions": list, "print": dict, "approval": dict,
             "errors": list}


def validate_report(data: Any, base: Path | None = None) -> list[str]:
    """Problems with a report (empty list = valid). With ``base``, listed files must exist relative to it."""
    if not isinstance(data, dict):
        return ["report is not a JSON object"]
    problems = [f"'{k}' missing or not a {t.__name__}" for k, t in _REQUIRED.items() if not isinstance(data.get(k), t)]
    if problems:
        return problems
    if data["schema"] != SCHEMA:
        problems.append(f"schema is {data['schema']!r}, expected {SCHEMA}")
    if data["status"] not in STATUSES:
        problems.append(f"status {data['status']!r} is not one of {list(STATUSES)}")
    if data["confidence"].get("level") not in CONFIDENCE:
        problems.append("confidence.level must be low, medium or high")
    if data["status"] == "needs_human" and not data.get("handoff_reason"):
        problems.append("needs_human report has no handoff_reason")
    if data["status"] == "draft_ready":
        for k in ("spec", "step", "stl", "drawing_pdf"):
            if not data["files"].get(k):
                problems.append(f"draft_ready report has no files.{k}")
    if data["approval"].get("required") is not True:
        problems.append("approval.required must be true: drafts always need the operator's approval")
    for a in data["assumptions"]:
        if not isinstance(a, dict) or not {"name", "value", "source"} <= set(a):
            problems.append(f"assumption {a!r} needs name, value and source")
    if base is not None:
        for k, v in data["files"].items():
            if v and not (base / v).exists():
                problems.append(f"files.{k} = {v} does not exist")
    return problems
