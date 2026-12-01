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
     partgen/ (M5)  datasheet -> dimension table (with provenance) -> feature plan -> model
                                  |
                       CadAdapter interface (core/adapter.py)
            ______________________|______________________
           |                      |                      |
     adapters/fake          adapters/solidedge     adapters/solidworks (M6)
     YAML files, tests/CI   COM via pywin32        COM via pywin32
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

## Output profiles

Text heights depend on how the sheet will be read. `report-a4` (dimensions 7 mm, notes 5 mm, labels 7 mm,
BOM 4.5 mm, balloons 7 mm on the sheet) is what stayed legible when A2/A3 sheets were shrunk onto A4 report
pages and read on a laptop. `plain` keeps the usual 3.5 mm.
