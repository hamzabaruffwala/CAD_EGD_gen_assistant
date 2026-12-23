# CAD EGD Gen Assistant

[![CI](https://github.com/hamzabaruffwala/CAD_EGD_gen_assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/hamzabaruffwala/CAD_EGD_gen_assistant/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**A CAD assistance tool for drawing generation in engineering design: data-driven drawing sets, model data
tools and drawing review, built to be driven by people *and* by AI assistants.** Solid Edge first, SolidWorks
next.

> Status: **pre-alpha (M0 + print parts)**. The core model, project file, BOM rules, a fake CAD adapter, the
> `cad-egd` command and Solid Edge part-property reading/writing are in place. **Print parts** are also in
> place: a part spec with provenance becomes a FreeCAD solid (STEP/STL/FCStd), a dimensioned drawing
> (SVG/PDF), and a check of the solid against the spec. Assembly drawing sets, review tools and the MCP
> connector follow in the milestones below. Expect breaking changes.

The methods and API workarounds here were proven by generating, and repeatedly revising, a full drawing set
(24 sheets: assemblies, exploded views with BOMs, sections and part drawings) by driving Solid Edge from
scripts. The lessons from that work — API calls that silently fail, BOM rules, text sizes that stay legible
when an A3 sheet is shrunk onto an A4 page — are being turned into reusable, tested code.

## What it does (and will do)

| Area | Today (M0) | Planned |
|---|---|---|
| Project file | One `cad-egd.yaml`: parts, materials, fasteners, drawing list, standards and output profile, with validation | per-project property mapping, colours |
| Model data | Read assemblies (fake adapter), build BOMs (opposite-hand parts merged, reference parts excluded, fastener rows added), write part names/materials with a dry run first | Solid Edge assembly reading (M1) |
| Drawings | – | Assembly, exploded, section and part sheets; auto scale; BOM tables; balloons; PDF/SVG export; dated review sets; *hand-edit mode* that keeps your own edits (M2) |
| Review | – | Rendered checks for clipped BOM text, overlaps, missing dimensions; drawing-vs-document comparison (M3) |
| AI integration | – | MCP server, Claude skill, and an optional cloud-to-PC job bridge (M4) |
| Part creation | **Print parts (FreeCAD):** part spec with every dimension tagged read / derived / assumed (plates, cylinders, any outline, turned profiles; holes with countersinks and counterbores, slots, cut-outs, pads, fillets, chamfers, patterns, mirrors) → STEP + STL + FCStd, single-part drawing (SVG + PDF) with assumed values flagged, re-measure check. **Solid Edge part edits:** holes with countersinks/counterbores, rectangle/slot/outline cuts and pads, revolves, fillets, chamfers, patterns, mirrors and opposite-hand copies on a copy of a `.par` | COTS parts from datasheets (M5); Solid Edge `.par`/`.dft` for engineering-grade parts |
| SolidWorks | – | Adapter behind the same interface (M6) |

See [docs/roadmap.md](docs/roadmap.md) for the milestones and [docs/architecture.md](docs/architecture.md) for
how the pieces fit.

## Install

```bash
pip install "git+https://github.com/hamzabaruffwala/CAD_EGD_gen_assistant"                 # core + fake adapter
pip install "cad-egd-gen-assistant[solidedge] @ git+https://github.com/hamzabaruffwala/CAD_EGD_gen_assistant"   # + Solid Edge (Windows)
```

Python 3.10+. The Solid Edge adapter needs Windows, a licensed Solid Edge (developed against 2024) and pywin32.

## Try it without CAD

The repo ships a small synthetic cart frame modelled with the `fake` adapter, so everything below runs on any
machine:

```console
$ cad-egd check examples/sample-project/cad-egd.yaml
Sample cart frame: 4 parts, 3 drawings (0 hand-edited), 2 fastener rows, cad=fake, profile=report-a4

$ cad-egd bom examples/sample-project/cad-egd.yaml F-001
Item  Part name             Material                    Qty
   1  Side rail             6061 Aluminium SHS 30 x 30  2
   2  Cross member          6061 Aluminium SHS 30 x 30  3
   3  Deck plate            6061 Aluminium sheet 2 mm   1
   4  Swivel caster 100 mm  Steel (COTS)                4
   5  M8 x 25 hex bolt      A2-70 stainless steel       16
   6  M8 nyloc nut          A2 stainless steel          16

$ cad-egd props examples/sample-project/cad-egd.yaml          # dry run: shows what would change
$ cad-egd props examples/sample-project/cad-egd.yaml --apply  # writes it
$ cad-egd inspect examples/sample-project/cad-egd.yaml "Cart frame.asm"
```

The side rail appears once with quantity 2 because its opposite-hand copy (`Side rail_mir.par`) is merged into
it, and the floor slab is left out because it is a reference part.

## Using it with Solid Edge

Export or inspect a single part with a hidden Solid Edge of its own (your open Solid Edge window is not touched):

```console
$ cad-egd se export stand.par --stl stand.stl --step stand.step   # STL always in millimetres; prints JSON
$ cad-egd se inspect stand.par                                     # features, named dimensions, overall size
$ cad-egd se drawing stand.par --dft stand.dft --pdf stand.pdf     # views + scale + size note; updates an existing .dft
$ cad-egd se edit stand.par --ops ops.json --out new/stand.par --stl new/stand.stl   # cad-egd/se-edit@1 ops, on a copy
```

`se edit` ops: `set_dimension`, `hole` (optional `countersink` / `counterbore`), `cut_rect` / `cut_slot` /
`cut_profile` and the matching `pad_*` (any outline of lines and arcs, on a plane offset as needed), `revolve_cut` /
`revolve_pad`, `fillet` / `chamfer` (edges picked by where they are), `pattern` and `mirror` copies on any shape,
a whole-body `mirror`, `save_mirrored` (the opposite-hand part) and `delete`. Each op is checked against the change
in volume and reported; the full reference is in [the edit-job-file skill](.claude/skills/edit-job-file/SKILL.md).

Set `cad: solidedge` and point `models:` at the folder holding your `.par`/`.asm` files. `cad-egd props` then
writes each part's title and material text through Solid Edge's file-properties component (Solid Edge itself
does not need to be running), and your drawing templates' parts lists pick them up. Always run without
`--apply` first and read the list of changes.

## Print parts with FreeCAD

Describe a part in a [part spec](docs/part-spec.md): a plate, a cylinder, any outline of lines and arcs, or a
turned profile, with holes (countersunk, counterbored), pockets, slots, cut-outs, bosses, pads, fillets, chamfers,
patterns and mirrors. Every number names its source. FreeCAD 1.x then does the modelling with no window, under its own Python (set
`CAD_EGD_FREECAD_PYTHON` if it is not found automatically):

```console
$ cad-egd part build   examples/print-parts/reader-adapter-plate.yaml --out out/plate
Reader adapter plate: 90.00 x 124.00 x 6.00 mm, volume 38.02 cm3, 1 solid, valid=True (FreeCAD 1.1.3)
  ...
  4 assumed dim(s) to confirm: mech_dx, mech_dy, plate_w, plate_h
$ cad-egd part drawing examples/print-parts/reader-adapter-plate.yaml --out out/plate   # SVG + PDF sheet
$ cad-egd part check   examples/print-parts/reader-adapter-plate.yaml out/plate/reader-adapter-plate.step
```

The drawing has the following:
- a front view, a plan, an end view and an isometric view (first-angle, hidden lines dashed);
- overall and pattern dimensions, and a lettered feature table;
- a title block marked **AI DRAFT - NOT APPROVED**;
- a **CONFIRM BEFORE PRINTING** list of every assumed value (values that depend on one carry a `*`).

`part drawing` also accepts a bare STEP file. Its holes are then measured from the solid, with no
provenance.

### Unattended AI drafts

`cad-egd part draft SPEC --out JOB/ai` runs the whole chain:
1. build the solid;
2. make the drawing;
3. check the solid against the spec;
4. write a Creality Print project, if the spec asks for one;
5. write [`report.json`](docs/report-json.md): files, measured size, every dimension with its provenance,
   assumptions, confidence and open questions.

The [`draft-print-part`](.claude/skills/draft-print-part/SKILL.md) Claude Code skill and [`CLAUDE.md`](CLAUDE.md)
define the workflow for a headless `claude -p` run:
- read the job's brief, treated as untrusted text;
- search model libraries;
- write the spec;
- draft;
- report.

The lessons behind it are in [docs/ai-modelling-playbook.md](docs/ai-modelling-playbook.md). Nothing is
approved automatically: the report always says `approval.required: true`.

`cad-egd print project OUT.3mf "Tag=base.stl@4+letters.stl@1"` writes a ready-to-open **Creality Print 7.3**
project from STL files. Each object's parts go on their own extruder (CFS slot), with process overrides on top
of a packaged SPARKX i7 template. `cad-egd print slots` lists the template's slots.
`cad-egd print settings PROJECT.3mf` shows a project's process settings; with `--set KEY=VALUE --out NEW.3mf` it writes
a copy with them changed and everything else (objects, colours, placement) kept.

`se edit`, `se drawing` and `print settings` take `--result FILE` to keep their JSON. The
[`edit-job-file`](.claude/skills/edit-job-file/SKILL.md) skill uses them to change a job's part, drawing or project as
asked, always on a copy for the operator to approve. The [`job-assistant`](.claude/skills/job-assistant/SKILL.md) skill is
the app's per-job conversation: the job folder is its working directory and it changes files in place (`--replace`),
with the app keeping every previous copy.

## Safety principles

* **Dry run first.** Commands that change CAD files show the change list and only write with `--apply`.
* **Your edits win.** Drawings marked `build: hand` are never regenerated; only agreed adjustments (such as
  text size) are applied to them.
* **Nothing is invented.** Generated part geometry records where every dimension came from; guesses are
  flagged on the drawing until someone confirms them.

## Community

* **Questions and ideas:** [Discussions](https://github.com/hamzabaruffwala/CAD_EGD_gen_assistant/discussions)
* **Bugs, feature requests and CAD test reports:** [Issues](https://github.com/hamzabaruffwala/CAD_EGD_gen_assistant/issues/new/choose)
* **Contributing:** [CONTRIBUTING.md](CONTRIBUTING.md). Testers with Solid Edge versions other than 2024, and
  anyone with SolidWorks, are especially welcome.
* **Security issues:** report privately, see [SECURITY.md](SECURITY.md).
* Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).

The Solid Edge API notes in [docs/solid-edge-pitfalls.md](docs/solid-edge-pitfalls.md) are useful even if you
never use this tool.

## Licence

[MIT](LICENSE). Solid Edge and SolidWorks are trademarks of their owners; this project is not affiliated with
or endorsed by Siemens or Dassault Systèmes.
