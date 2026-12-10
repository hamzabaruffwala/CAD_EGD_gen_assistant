# `report.json` (`cad-egd/report@1`)

The result of one AI draft, written to the job's `ai/` folder. The Solv3D app reads it to show the review
panel (drawing, 3D view, provenance, assumptions, open questions) and the **Approve / Request changes /
Discard** buttons. Code writes it, never the AI:

- `cad-egd part draft SPEC --out DIR` writes it after building, drawing and checking the part;
- `cad-egd part handoff --out DIR --reason ...` writes it when the run leaves the part to a person.

`cad-egd part validate-report DIR/report.json` checks a file against this contract (exit 0 = valid). Within
`@1`, fields are only ever **added**; a breaking change gets a new schema string.

## Fields

| Field | Type | Meaning |
|---|---|---|
| `schema` | str | `cad-egd/report@1` |
| `generated_at` | str | ISO 8601 UTC |
| `tool` | object | `{name: "cad-egd", version, engine: "freecad", engine_version}` |
| `status` | str | `draft_ready`, `check_failed`, `failed` or `needs_human` (below) |
| `job` | str | job reference from the spec (`""` if none) |
| `part` | object | `{name, part_number, material, process, description}` (`{}` without a spec) |
| `files` | object | paths **relative to the report's folder**: `spec`, `step`, `stl`, `fcstd`, `drawing_svg`, `drawing_pdf` (the engineering sheet), `concept_svg`, `concept_pdf` (the customer's proof-of-concept sheet: diagram and overall sizes only), and `creality_3mf` (when the spec has `print.creality`) |
| `measured` | object | `size_mm [x, y, z]`, `volume_cm3`, `solids`, `valid`, `solid_mass_g` (100 % infill upper bound; real prints are lighter) |
| `check` | object | `{passed, items: [{what, expected, measured, ok}], measured: {...}}` from `part check` |
| `dimensions` | list | every dim: `{name, value, prov, source, expr?, depends_on_assumed?}` |
| `assumptions` | list | every **assumed** dim: `{name, value, source, used_by: [feature ids]}` |
| `warnings` | list[str] | design-rule warnings (thin walls, thin skin) |
| `library_search` | list | from the spec's `review.library_search`: `{site, query, result, url?}` |
| `confidence` | object | `{level, requested, reasons}`: `low`, `medium` or `high`, after the caps below |
| `open_questions` | list[str] | the spec's `review.open_questions`, then one "Confirm <dim> = <value> (<source>)" per assumption |
| `print` | object | the spec's `print` section (orientation, supports, settings, `creality`) |
| `approval` | object | always `{required: true, approved: false}`; only the operator approves, in the app |
| `errors` | list[str] | stage errors (`spec: ...`, `build: ...`, `drawing: ...`, `check: ...`, `creality project: ...`) |
| `handoff_reason` | str | `needs_human` only: why nothing was modelled |

## Status

| Status | When | Exit code of `part draft` |
|---|---|---|
| `draft_ready` | the spec loaded, the solid built, and the solid matches the spec | 0 |
| `check_failed` | files were written but the solid does not match the spec | 3 |
| `failed` | the spec was invalid, or the build failed; `errors` says why | 1 |
| `needs_human` | `part handoff`: deliberately not modelled (library match, vague brief, unsupported shape) | 0 |

`draft_ready` never means approved: everything stays a draft until the operator presses Approve.

## Confidence caps

The AI proposes `review.confidence` in the spec (default `medium`), and the code caps it:

- a status other than `draft_ready` caps it at `low`;
- any assumed dimension, or any design-rule warning, caps it at `medium`.

So `high` needs a part where every number was read or derived, with no warnings, that passed the check.
