# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/) (pre-1.0: minor versions may break things).

## [Unreleased]

### Added
- **Comprehensive Solid Edge edits** (`cad-egd/se-edit@1` gains ops and optional fields only):
  - `hole` takes `countersink: {diameter, angle, face, inward}` (a cone revolved about the hole axis; Solid Edge's own
    countersink hole failed on synchronous parts) or `counterbore: {diameter, depth, face, inward}`;
  - `cut_slot` / `pad_slot`, `cut_profile` / `pad_profile` (any outline of lines and `{via, to}` arcs), an `angle` on
    rectangles, `offset` to move the sketch plane along its normal, and `symmetric` for pads and blind cuts;
  - `revolve_cut` / `revolve_pad` (an outline turned about an axis line);
  - `fillet` / `chamfer` with edge selectors (`where`, `axis`, `at`, `near`, `within`, `kind`);
  - `pattern` (linear, grid, circle) and `mirror` (x, y, xy) copies on any hole, cut or pad;
  - `mirror` (whole body, about a plane; must be the last op, since Solid Edge adds no features to a body after a
    mirror: later ops are refused with that reason) and `save_mirrored` (the opposite-hand part, written next to
    `--out` and listed under `files`);
  - `se inspect` and the edit's before/after report `bounds_mm`.
  Sketch points are mapped through the profile's own frame, so offset planes that Solid Edge orients the other way
  still put shapes where they were asked.
- **Part spec shapes** (`cad-egd/partspec@1` gains optional fields only): `profile` base (any outline, extruded) and
  `revolve` base ([r, z] profile about Z); features `slot`, `cutout`, `pad`, `fillet`, `chamfer` and `mirror`. Fillets,
  chamfers and mirrors act on the part built so far, in order; a mirror keeps every earlier cut on both sides. New
  examples: teardrop pin, strap clip, turned knob. `core/outline.py` holds the shared sketch geometry.
- The AI-modelling playbook lists which tool makes which shape, and the `edit-job-file`, `job-assistant` and
  `draft-print-part` skills carry the full op reference, so drafts and edits try outlines, slots, revolves, fillets
  and mirrors before handing a part off, and say plainly what still can't be done (reshaping an STL, editing a part
  that already holds a body mirror).

- **Solid Edge in the background:** `cad-egd se export PART --stl OUT [--step OUT]` and `cad-egd se inspect PART`
  (`adapters/solidedge/session.py`). Each run starts its own hidden Solid Edge (`DispatchEx`, alerts off) and quits
  it, so an open Solid Edge window is never touched. STL always comes out in **millimetres**: Solid Edge's own STL
  unit option is left alone, the export is read back, scaled by the unit its log names and rewritten as binary,
  and the log beside it is rewritten to say millimetres. `inspect` prints features, named dimensions (mm / degrees)
  and the overall size as JSON. Needs the `solidedge` extra (pywin32).
- **`cad-egd se drawing PART --dft OUT [--pdf OUT]`:** makes a Solid Edge drawing from a part on the ISO Metric draft
  template: front, top and right views folded from the front plus an isometric view, at the largest standard scale that
  fits (a view's range carries a fixed margin that does not scale, so the fit uses the part's real size), the title, and a
  note box with the scale, the overall size and the named model dimensions. When the `.dft` exists its views are
  updated to the part instead (`UpdateAll`). Placed dimensions are left to the person drawing: retrieving model
  dimensions through the API failed on ordered parts.
- **`cad-egd se edit PART --ops OPS.json --out NEW [--stl NEW.stl]`:** applies `cad-egd/se-edit@1` ops to a copy of a
  part (`set_dimension` with `lock`, `hole`, `cut_rect`, `pad_circle`, `pad_rect`, `delete`) and reports, for each op,
  whether it took, plus size and volume before and after and the dimensions after. Synchronous parts keep their
  dimensions in PMI (reached through Part.tlb type info); a dimension drives the geometry only when locked, and a value
  Solid Edge keeps is reported as failed. A through cut is sketched on a parallel plane just outside the part and the
  direction that removes the most is kept, because Solid Edge's through-all goes one way from its plane and a part can sit
  on both sides of it (found when a thickened part kept half its hole). Blind cuts and pads try both sides of the plane
  and keep the one that changes the volume the right way. Exit 3 when an op failed.
- **`cad-egd print settings PROJECT [--set K=V --out NEW]`:** shows or changes a Creality Print project's process
  settings on a copy; every other entry is copied byte for byte.
- `--result FILE` on `se edit`, `se drawing` and `print settings`; `--scale` on `se drawing`.
- **Fixed:** `se drawing` failed after any `se edit` had run on the machine ("no attribute 'AddPartView'"): reaching a
  synchronous part's PMI generated win32com wrappers for Part.tlb, and from then on drawings came back part-typed. PMI
  is now fetched with a plain property-get by dispatch id, and no wrappers are generated.
- **`job-assistant` skill** and `--replace` on `se edit` / `print settings`: the Solv3D app's per-job conversation works
  in the job folder like a repo (answers questions, changes and makes files in place); the app keeps the backups.
- **`edit-job-file` skill:** the headless workflow for the Solv3D app's "Ask AI to change this": one target file, work
  only in the edit's own folder, finish with `result.json` and `summary.md`.
- **Concept sheet for customers:** `part draft` and `part drawing` also write `<stem>-concept.svg/.pdf`: the diagram and its
  overall sizes only, visible lines, a small title block ("PRELIMINARY CONCEPT FOR APPROVAL", material, scale, date) and
  no feature table, notes, CONFIRM list or `*` marks. The report gains the optional `files.concept_svg` and
  `files.concept_pdf` (`cad-egd/report@1` only gains optional fields). The engineering sheet is unchanged.
- **Print parts (FreeCAD):** part spec `cad-egd/partspec@1` (plate/cylinder base; holes with
  countersink/counterbore/lead-in, pockets, bosses; rect/circle/linear patterns). Every number is tagged
  read / derived / assumed with a source; expressions are allowed and checked on load (`core/partspec.py`,
  `docs/part-spec.md`).
- FreeCAD adapter: STEP/FCStd reading and FCStd part properties, run under FreeCAD's own Python
  (`adapters/freecad`, `CAD_EGD_FREECAD_PYTHON`).
- `cad-egd part build | drawing | check`: spec → STEP + STL + FCStd; a single-part drawing sheet in SVG + PDF,
  using TechDraw hidden-line views, `report-a4` text sizes, a feature table and a CONFIRM list of assumed
  values; and a re-measure of a solid against its spec.
- Dependency-free SVG/PDF sheet writer (`drawing/sheet.py`).
- `freecad` pytest marker; FreeCAD tests are skipped when FreeCAD is not installed.
- **AI drafts:** `cad-egd part draft` (build → drawing → check → Creality project → `report.json`),
  `cad-egd part handoff` (a `needs_human` report when nothing should be modelled) and
  `cad-egd part validate-report`. The `cad-egd/report@1` contract is in `docs/report-json.md`; confidence is
  capped by assumptions, warnings and check results.
- **Creality Print 7.3 projects** without the GUI: `printprep/creality3mf.py` and
  `cad-egd print project | slots`. Objects have parts on separate extruders, process overrides go on top of a
  packaged SPARKX i7 template, and the writer checks material/slot, bed fit and prime-tower clearance.
  Includes a dependency-free STL reader.
- `docs/ai-modelling-playbook.md`: library search, provenance, fit coupons, FDM design rules, orientation,
  multi-colour, and Creality project facts learned on real print jobs.
- Claude Code skill `.claude/skills/draft-print-part` and a repo `CLAUDE.md`, defining the headless
  `claude -p` workflow the Solv3D app will start.
- CAD-neutral core model (`Vec3`, `BBox`, `Occurrence`, `Assembly`, `PartProps`) in SI units.
- BOM rules: opposite-hand (`_mir`) parts merged, reference parts excluded, fastener rows appended.
- `cad-egd.yaml` project file with validation and output profiles (`plain`, `report-a4`).
- Fake YAML-backed CAD adapter for tests, CI and trying the tool without a licence.
- Solid Edge adapter: part properties through `SolidEdge.FileProperties` (assembly reading in M1).
- `cad-egd check | props | bom | inspect` commands; `props` is a dry run unless `--apply` is given.
- Synthetic sample project, tests, and CI on Linux and Windows.
- Documentation: architecture, roadmap, Solid Edge API pitfalls.
- Community and security files: contributing guide, code of conduct, security policy, support page, issue and
  discussion forms, pull request template, code owners and Dependabot configuration.

### Fixed
- **Solid Edge could open a stub document:** `Documents.Open` sometimes returned an object without the document's
  members, so `se inspect` reported no features and edits found nothing to work on. `open_doc` now takes the document
  from `app.Documents` by its full name, checks its model is loaded and reopens it otherwise.
- FreeCAD measurements use `optimalBoundingBox`: `BoundBox` was loose around revolved faces (a 30 mm knob measured 32.6).
