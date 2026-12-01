# Roadmap

Each milestone ends with a tagged release and a test checklist that a tester runs on real CAD.

## M0: foundations (this release)
- [x] Repo, MIT licence, CI on Linux and Windows with the fake adapter
- [x] CAD-neutral core model and BOM rules (mirror merge, reference exclusion, fastener rows)
- [x] `cad-egd.yaml` project file with validation and output profiles
- [x] `cad-egd check | props | bom | inspect`
- [x] Solid Edge part properties through the file-properties component (to be confirmed on real files in M1)

## M1: Solid Edge model data
- Read assemblies: occurrences, file paths, range boxes, include-in-BOM / reference flags, sub-assemblies
- Set occurrence quantities for opposite-hand parts (the route that sticks in parts lists)
- Per-project property mapping (which property your templates' parts lists read)
- Real-CAD test checklist

## M2: drawing builder
- Sheets from templates: assembly, exploded, section and part sheets
- Scale choice from model size and sheet area; part sheets in bands and columns
- Exploded-view fit using projected part outlines, kept clear of the BOM and notes block
- Parts lists: text styles, column widths that fit the longest entry, fastener rows
- View labels, notes, title-block fields (drawn by, date, scale)
- Text size by output profile, including on hand-edited drafts
- Export PDF and SVG; dated review folders that never overwrite earlier sets

## M3: review and checking
- Render each sheet; check for clipped BOM text, overlapping views and labels, balloons off the border
- Missing overall dimensions and hole positions
- First/third-angle and standards checklist
- Drawing-vs-report comparison (materials, quantities, names)

## M4: AI integration
- MCP server (stdio, Windows) exposing inspect / props / bom / build / review
- Claude skill: drafting rules, BOM conventions, review checklist, API pitfalls
- Optional bridge: file-queue agent for cloud AI sessions; setup guide and security notes

## M5: part creation (experimental)
- Datasheet or drawing -> dimension table with provenance (read / derived / assumed)
- The user chooses the level per part: **interface-accurate** (envelope, mounting holes, ports, mating faces
  exact; the rest simplified) in v1; **full detail** is a later research track
- Feature plan (JSON) -> model through the adapter -> render and measure against the source

## M6: SolidWorks adapter
- Same interface; needs a tester with SolidWorks
