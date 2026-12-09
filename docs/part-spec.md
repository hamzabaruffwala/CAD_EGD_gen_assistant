# Part spec reference (`cad-egd/partspec@1`)

A part spec describes one printable part as a **base shape plus features**, with **provenance on every
number**. It is the input to `cad-egd part build | drawing | check` and the file an AI draft writes first.
Examples: [`examples/print-parts/`](../examples/print-parts).

```yaml
schema: cad-egd/partspec@1      # optional; this version is the default
name: Reader adapter plate      # required: drawing title
part_number: reader-adapter-plate   # optional: file stem and title block (else the name is used)
job: J-0006                     # optional: job reference, shown in the title block if there is no part number
material: PETG                  # required (free text)
process: FDM                    # required: FDM | SLA | SLS | CNC | laser | other
units: mm                       # only mm
description: ...                # optional
dims: {...}                     # required: every number, with provenance (below)
base: {...}                     # required: plate or cylinder
features: [...]                 # optional: holes, pockets, bosses
notes: [...]                    # optional: extra drawing notes
print: {...}                    # optional: print intent (drawing notes, Creality project)
review: {...}                   # optional: AI review data copied into report.json
```

## Dims and provenance

```yaml
dims:
  reader_dx: {value: 67, prov: read,    source: "installation guide rev 1.3 p.6"}
  mech_dx:   {value: 49, prov: assumed, source: "scaled off the listing photo"}
  t:         {value: 6,  prov: derived, source: "M4 x 10 csk screw into a 5 mm insert"}
  win_h:     {expr: "win_h0 + 2 * win_dy", prov: derived}
```

| `prov` | Meaning | Rules |
|---|---|---|
| `read` | Taken from a document, datasheet, drawing, or a measurement the customer gave | `source` required: cite it (doc, page, photo, message) |
| `derived` | Calculated or chosen by a stated rule (clearance, wall, house style) | `value` + `source`, or `expr` over other dims |
| `assumed` | A guess | `source` required (why this guess). Listed under **CONFIRM** on the drawing and in `report.json`; anything computed from it gets a `*` |

Expressions use `+ - * / ** %`, parentheses, `min max abs sqrt round`, and `sin cos tan` (degrees). An
expression must use at least one dim, so constants cannot slip in without a source.

## Parameters

A geometry parameter is a **dim name** (`plate_w`), an **expression** (`"plate_w / 2 - 6"`) or an
**inline dim** (`{value: 3, prov: derived, source: "..."}`). Bare numbers are refused. The only exceptions
are positions of exactly `0`, countersink `angle`, pattern `count` and `start_angle`.

## Coordinates

Millimetres. The base sits on the print bed with its bottom face at z = 0, centred on the origin in X and Y.
`from: top` is the face at z = thickness (or height); `from: bottom` is the bed face. Model the part **in
its print orientation**.

## Base

| `type` | Required | Optional |
|---|---|---|
| `plate` | `width` (X), `depth` (Y), `thickness` (Z) | `corner_radius`, `bottom_chamfer`, `top_chamfer` |
| `cylinder` | `diameter`, `height` | `bottom_chamfer`, `top_chamfer` |

A `bottom_chamfer` of about 0.4 to 0.6 mm hides elephant's foot.

## Features

Common keys: `id` (unique; default `<type>-<n>`), `from` (`top` or `bottom`), `at` (`[x, y]` or a list of
them; default `[0, 0]`), `pattern`, `thread` (callout text such as `M4 thread-forming`), `note`.

| `type` | Required | Optional |
|---|---|---|
| `hole` | `diameter`, `depth` (dim or `thru`) | `countersink: {diameter, angle=90, recess}`, `counterbore: {diameter, depth}`, `lead_in` |
| `pocket` | `width`, `length`, `depth` (dim or `thru`) | `corner_radius` |
| `boss` | `diameter`, `height` | (adds material on the chosen face) |

A `thru` hole or pocket also goes through any boss.

Patterns repeat a feature around each `at` point:

| `pattern.type` | Keys | Points |
|---|---|---|
| `rect` | `dx`, `dy` | 4 corners of a dx × dy rectangle, centred (dimensioned on the plan) |
| `circle` | `diameter`, `count`, `start_angle` (deg) | equally spaced on the pitch circle |
| `linear` | `count`, `dx`, `dy` | `count` points, stepping by (dx, dy) |

## Checks done when loading

- Unknown keys and types are refused, as are missing sources, cycles and bare numbers.
- Positive sizes are required, and corner radii must be less than half a side.
- Chamfers must be less than half the height.
- A hole or pocket that breaks out of the base, or a boss that overhangs it, is an error.
- A blind depth deeper than the base, a countersink or counterbore no bigger than its hole, or one deeper
  than the base, is an error.
- A wall under 1.2 mm between a feature and the edge, or under 0.6 mm of skin below a blind hole, is a
  **warning**. It is printed by `part build` and listed in the report.

## `print` and `review`

```yaml
print:
  orientation: front face down; countersinks open upward, no supports   # drawing note
  supports: none
  layer_height: 0.2
  walls: 6
  infill: 40% gyroid
  creality:                 # optional: write a Creality Print project (see printprep/creality3mf.py)
    slot: 3                 # CFS slot (1-4) holding the material
    process: {wall_loops: "6", sparse_infill_density: "40%"}   # Creality process keys, string values
review:
  confidence: medium        # low | medium | high (capped by the rules in docs/report-json.md)
  library_search: [{site: MakerWorld, query: "...", result: "..."}]
  open_questions: ["Measure the bolt pattern"]
```
