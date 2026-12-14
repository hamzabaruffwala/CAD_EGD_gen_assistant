# Architecture

```
            people                     AI assistants (Claude Desktop/Code, other MCP clients)
              |                                   |
          cad-egd CLI                       MCP server (M4)  <-- Claude skill: drafting rules, checklists
              \___________________ ________________/
                                  v
          config/  cad-egd.yaml  ->  Project (parts, fasteners, drawings, standards, output profile)
                                  |
     core/  CAD-neutral model:  Assembly, Occurrence, BBox, PartProps, BOM rules
     drawing/ (M2)  layout, scale choice, dimension rules, parts lists, hand-edit preservation
     review/  (M3)  rendered-sheet checks, drawing-vs-report comparison
     core/partspec  part spec: base + features, every dim read / derived / assumed (print parts)
     partgen/       spec -> solid (freecad_build: STEP + STL + FCStd; check = re-measure vs spec)
     drawing/       techdraw_part: single-part sheets: engineering (views, dims, feature table, CONFIRM, title block) + customer concept (diagram, overall sizes, small title block)
                    sheet: plain SVG + PDF writer (no dependencies)
     partgen/draft  one AI-draft run: build -> drawing -> check -> Creality 3MF -> report.json
     printprep/     STL reader, Creality Print 7.3 project 3MF writer (packaged settings template)
     report.py      report.json contract (cad-egd/report@1) + validator
                                  |
                       CadAdapter interface (core/adapter.py)
            ______________________|______________________
           |                      |                      |                        |
     adapters/fake          adapters/solidedge     adapters/freecad           adapters/solidworks (M6)
     YAML files, tests/CI   COM via pywin32        subprocess under FreeCAD's COM via pywin32
                            (session.py: a hidden  own Python (worker.py)
                            instance per job for
                            STL (mm)/STEP export,
                            inspect, drawings and
                            se-edit@1 edits on a
                            copy)
                                  |
                      bridge/ (M4, optional): file-queue agent so a cloud AI session
                      can run jobs on the PC that has the CAD licence
```

## Principles

* **One interface, many CAD programs.** Everything above the adapter line works on the objects in
  `core/model.py`, so BOM rules, layout maths and checks are written and tested once. An adapter only
  translates: open a file, read occurrences and boxes, read/write properties and (from M2) place views,
  dimensions and parts lists.
* **Configuration, not code, per project.** A project's names, materials, fasteners and drawing list live in
  `cad-egd.yaml`. On the 24-sheet set this toolkit was developed against, one codebase built every sheet; only the table changed.
* **The fake adapter is a first-class citizen.** It backs the test suite, CI, the examples and anyone trying the
  tool without a licence. Real-CAD behaviour that matters to the logic (for example, how mirrored parts are
  named) is reproduced in it.
* **Dry run, then apply.** Writers return `{field: (old, new)}` and only write when asked.

## Key objects

| Object | Meaning |
|---|---|
| `Vec3`, `BBox` | Points and axis-aligned boxes in metres, assembly coordinates |
| `Occurrence` | One placed part or sub-assembly: file, box, BOM flags, quantity override, children |
| `Assembly` | Top-level occurrences; `walk()` visits all, `bbox()` gives the overall size |
| `PartProps` | Title, document number, material text, CAD material, COTS flag, custom properties |
| `BomRow` / `ExtraRow` | A parts-list row; extra rows are unmodelled items such as fasteners |
| `Project` | The loaded `cad-egd.yaml` |

## BOM rules (core/bom.py)

1. Only top-level occurrences by default (a sub-assembly is one row, as on an exploded sheet).
2. Reference-only and excluded occurrences are skipped.
3. Opposite-hand copies named `<base>_mir<n>.<ext>` count towards `<base>.<ext>` (pattern configurable).
4. Rows keep first-seen order; names and materials come from the project's parts table, falling back to the
   file name.
5. Fastener rows for that sheet are appended.

## FreeCAD worker (adapters/freecad)

FreeCAD 1.x bundles its own Python (3.11), and the package may run on any Python, so FreeCAD never gets
imported into the package. `runtime.run(op, request)` writes a JSON request and runs
`<FreeCAD>/bin/python.exe -I worker.py <op> request.json reply.json`, then reads the reply. `worker.py` uses
the standard library and FreeCAD only. Its ops:

- `build`: plan → solid → STEP, STL and FCStd, plus a measurement;
- `measure`: bounding box, volume, and the cylindrical and conical faces;
- `project`: TechDraw `projectEx` hidden-line views, as polylines;
- `read_shapes`, `read_props`, `write_props`.

The interpreter comes from `CAD_EGD_FREECAD_PYTHON`, or else from the newest `Program Files\FreeCAD*`.
Tests that need FreeCAD carry the `freecad` marker and are skipped when it is missing, so CI stays green.

## Print-part pipeline

```
part spec (YAML/JSON) --parse_spec--> PartSpec (dims with provenance, resolved params, warnings)
      |                                  |
      | plan() (numbers only)            | assumptions(), expected_bbox(), expected_holes()
      v                                  v
FreeCAD worker build ------> STEP --> worker measure --> compare() --> CheckResult (part check)
                              |
                              +-----> worker project --> make_sheet() --> Canvas --> SVG + PDF
```

The drawing is laid out in Python from the projected polylines and the spec, so its content (dimensions,
feature table, CONFIRM list, title block) is tested without FreeCAD. The sheet size is A3, or A2 when the
`report-a4` text heights leave no room for 1:1.

## AI drafts (headless `claude -p`)

```
Solv3D app ──writes──► <job>/ai/brief.md (untrusted)
     │
     └─ claude -p (cwd = this repo, --add-dir <job>, Read/Write/Edit/Glob/Grep/WebSearch + cad-egd only)
           │  skill .claude/skills/draft-print-part
           ├─ library search ── match ──► cad-egd part handoff ──► report.json (needs_human)
           └─ <job>/ai/<part>.yaml ──► cad-egd part draft ──► STEP/STL/FCStd, drawing SVG+PDF, .3mf,
                                                              report.json (draft_ready | check_failed | failed)
Solv3D app ◄──reads── report.json ──► review panel ──► operator approves / requests changes / discards
```

`report.json` is generated by code from the spec and the measured results; the AI only writes the spec,
including its `review` section. The contract is in `docs/report-json.md`.

## Output profiles

Text heights depend on how the sheet will be read. `report-a4` (dimensions 7 mm, notes 5 mm, labels 7 mm,
BOM 4.5 mm, balloons 7 mm on the sheet) is what stayed legible when A2/A3 sheets were shrunk onto A4 report
pages and read on a laptop. `plain` keeps the usual 3.5 mm.
