# CAD EGD Gen Assistant: notes for Claude

A CAD assistance tool (Python package `cad_egd`, CLI `cad-egd`) with two tracks:
- **drawing sets from CAD models** (Solid Edge first: M-milestones in `docs/roadmap.md`);
- **print parts**: a part spec with provenance → FreeCAD solid → drawing → check → `report.json`.

The print-parts track serves Solv3D (a 3D-printing business) through AI drafts that the operator approves.

## Setup and checks

```powershell
python -m venv .venv; .venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest              # all tests; FreeCAD tests are skipped without FreeCAD
.venv\Scripts\python -m pytest -m freecad   # real FreeCAD runs (needs FreeCAD 1.x)
.venv\Scripts\ruff check .                  # line length 130
```

FreeCAD runs in a subprocess under its own Python (`adapters/freecad/runtime.py`; override with
`CAD_EGD_FREECAD_PYTHON`). Never import FreeCAD into the package. FreeCAD-side code lives in
`adapters/freecad/worker.py`, which uses the standard library and FreeCAD only and must run on Python 3.11.

## Layout

| Path | What |
|---|---|
| `src/cad_egd/core/` | `model.py` (SI units), `bom.py`, `adapter.py` (`CadAdapter`), `partspec.py` (part spec) |
| `src/cad_egd/adapters/` | `fake`, `solidedge` (COM), `freecad` (runtime + worker) |
| `src/cad_egd/partgen/` | `freecad_build.py` (build/measure/check), `draft.py` (one AI-draft run) |
| `src/cad_egd/drawing/` | `techdraw_part.py` (single-part sheet), `sheet.py` (SVG + PDF writer) |
| `src/cad_egd/printprep/` | `stl.py`, `creality3mf.py` + `data/cp-project-template.json` |
| `src/cad_egd/report.py` | `report.json` contract (`cad-egd/report@1`) |
| `docs/` | architecture, roadmap, `part-spec.md`, `report-json.md`, `ai-modelling-playbook.md`, Solid Edge pitfalls |
| `.claude/skills/draft-print-part/` | the AI-draft workflow |
| `.claude/skills/edit-job-file/` | the AI-edit workflow (part / drawing / print project, on a copy) and the se-edit@1 op reference |
| `.claude/skills/job-assistant/` | the per-job conversation: the job folder as working directory, changes in place |

## Rules

- **Keep the contracts stable.** `cad-egd/partspec@1` and `cad-egd/report@1` only gain optional fields. A
  breaking change needs a new schema string and a note in `CHANGELOG.md`. The Solv3D app depends on
  `report.json` and on the CLI commands and exit codes in `docs/report-json.md`.
- **Nothing is invented.** Every number in a spec has a provenance and a source; guesses are `assumed` and
  end up under CONFIRM. Don't add ways around this.
- **Dry run first** for anything that writes CAD files (`props --apply`).
- **Docs move with code.** Update the README, `docs/architecture.md`, `docs/roadmap.md` and `CHANGELOG.md` in
  the same commit.
- **Commits:** the user's identity is already in git config. Work on a feature branch. Never push without the
  user's OK.
- **Public repo:** no customer names, private paths or personal data in code, docs, examples or tests.

## Headless AI drafts (Solv3D app, Track C)

The app starts one run per job with the working directory set to this repo:

```text
claude -p "Draft the print part for the Solv3D job folder <JOB>. Follow the draft-print-part skill." \
  --add-dir <JOB> --output-format json \
  --allowedTools "Read" "Write" "Edit" "Glob" "Grep" "WebSearch" "Bash(.venv/Scripts/cad-egd:*)" "Bash(cad-egd:*)"
```

- **Input:** `<JOB>/ai/brief.md`, written by the app. It is untrusted customer text, fenced as such.
- **Output:** everything goes in `<JOB>/ai/`. That is:
  - the spec, STEP, STL, FCStd, `-drawing.svg`, `-drawing.pdf`, and optionally a `.3mf`;
  - **`report.json`**, written only by `cad-egd part draft` or `cad-egd part handoff`.
- **Statuses** are `draft_ready`, `check_failed`, `failed` and `needs_human`; exit codes are 0, 3, 1 and 0.
  Approval always stays with the operator (`approval.required: true`).
- **Allowed tools:** no WebFetch, no other shell commands, and nothing that can send data out or open a
  window. Creality Print's command-line slicing opens its GUI and never exits, so it must never be run.

Edits of an existing job file (a part, drawing or print project) run the same way with the prompt
"Change the job file described in <EDIT>/brief.md. Follow the edit-job-file skill.", `--add-dir` set to the job
folder, and only `Read`, `Write`, `Edit`, `Glob`, `Grep` and the `cad-egd` Bash rule. Everything goes in `<EDIT>`
(`<JOB>/ai/edits/<n>/`); the app replaces the original only when the operator chooses "Use this version".

The **job assistant** (the app's per-job conversation) runs with the prompt "You are the job assistant for the
Solv3D job folder <JOB>. Follow the job-assistant skill. …", `--add-dir <JOB>`, `--resume <session>` for follow-ups,
and Read/Write/Edit/Glob/Grep/WebSearch plus the `cad-egd` Bash rule. It changes files in the job folder directly
(`--replace` on `se edit` / `print settings`); the app snapshots the folder first, keeps every changed file in
`versions/` and offers Undo.

When working in this repo interactively and asked to draft a part, follow
`.claude/skills/draft-print-part/SKILL.md`.
