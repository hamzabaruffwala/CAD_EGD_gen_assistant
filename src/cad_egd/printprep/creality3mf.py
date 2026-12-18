"""Write a ready-to-open Creality Print 7.3 project (.3mf) without the GUI.

Creality Print's command-line slicing does not work (it opens the full window and never exits), but a
hand-written project 3MF opens and slices normally. The layout is BambuStudio's 3MF dialect:

* ``3D/3dmodel.model`` - one ``<object>`` per printable object, made of ``<component>``s that point at
  ``3D/Objects/object_N.model``; build items carry the bed position, with ``z = h / 2``;
* ``3D/Objects/object_N.model`` - the meshes, **centred on z = 0** (the item transform lifts them onto the bed);
* ``Metadata/model_settings.config`` - object and part names and each part's ``extruder`` (CFS slot);
* ``Metadata/project_settings.config`` - the full settings JSON (from the packaged template). Per-extruder
  keys such as ``outer_wall_speed`` are LISTS. ``different_settings_to_system`` is ``[process keys
  ";"-joined, "" per filament, "" for the printer]``;
* ``Metadata/creality.config``, ``[Content_Types].xml``, ``_rels/.rels``, ``3D/_rels/3dmodel.model.rels``.

The template (``data/cp-project-template.json``) is a Creality Print 7.3.3 project config for a SPARKX i7
0.4 nozzle, "0.20mm Standard", with 4 CFS slots: 1 white PLA, 2 black PLA, 3 black PETG, 4 blue PLA as of
2026-11-27. Check the slots before relying on them, or pass your own template exported from a current project.
To validate a written project, open it once in Creality Print. Its log
(``%APPDATA%\\Creality\\Creality Print\\7.3\\log\\debug_<date>.log.0``) reports
``format=bbs_3mf result=true objects=N``.
"""

from __future__ import annotations

import json
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr

from .stl import Mesh, read_stl

NS = ('xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
      'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
      'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p"')
REL_TYPE = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
IDENTITY_4 = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"
#: keep this area clear for the prime/wipe tower on the 260 x 260 bed (centre x, y, half-size)
PRIME_TOWER = (110.0, 225.0, 25.0)


class ProjectError(ValueError):
    pass


@dataclass
class Part:
    mesh: Mesh
    extruder: int
    name: str = ""


@dataclass
class PrintObject:
    name: str
    parts: list[Part]
    position: tuple[float, float] | None = None  # bed x, y of the object's centre; None = auto-place

    @classmethod
    def from_stl(cls, path: str | Path, extruder: int, name: str = "") -> PrintObject:
        p = Path(path)
        return cls(name or p.stem, [Part(read_stl(p), extruder, name or p.stem)])


@dataclass
class Project:
    objects: list[PrintObject]
    process: dict[str, str] = field(default_factory=dict)
    title: str = ""
    #: multiply the purge volume between two slots, e.g. {(4, 1): 1.5} for dark blue -> white
    flush_scale: dict[tuple[int, int], float] = field(default_factory=dict)


def load_template(path: str | Path | None = None) -> dict[str, Any]:
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    text = resources.files("cad_egd.printprep").joinpath("data/cp-project-template.json").read_text(encoding="utf-8")
    return json.loads(text)


def slots(cfg: dict[str, Any]) -> list[dict[str, str]]:
    """The template's filament slots: number (1-based), type, colour and preset name."""
    return [{"slot": str(i + 1), "type": t, "colour": c, "preset": p}
            for i, (t, c, p) in enumerate(zip(cfg["filament_type"], cfg["filament_colour"], cfg["filament_settings_id"],
                                              strict=True))]


def slot_for(cfg: dict[str, Any], material: str, colour: str | None = None) -> int:
    """First slot holding ``material`` (and ``colour`` as #rrggbb, if given); raises if none does."""
    for s in slots(cfg):
        if s["type"].upper() == material.upper() and (colour is None or s["colour"].lower() == colour.lower()):
            return int(s["slot"])
    have = ", ".join(f"{s['slot']}={s['type']} {s['colour']}" for s in slots(cfg))
    raise ProjectError(f"no slot holds {material}{' ' + colour if colour else ''} (slots: {have})")


def check_material(cfg: dict[str, Any], slot: int, material: str) -> None:
    n = len(cfg["filament_type"])
    if not 1 <= slot <= n:
        raise ProjectError(f"slot {slot} does not exist (the template has {n})")
    have = cfg["filament_type"][slot - 1]
    if have.upper() != material.upper():
        raise ProjectError(f"slot {slot} holds {have}, not {material}")


def apply_process(cfg: dict[str, Any], process: dict[str, Any]) -> None:
    for k, v in process.items():
        if k not in cfg:
            raise ProjectError(f"unknown Creality setting '{k}'")
        v = str(v)
        cfg[k] = [v] * len(cfg[k]) if isinstance(cfg[k], list) else v  # some keys are per-extruder lists
    n = len(cfg["filament_colour"])
    cfg["different_settings_to_system"] = [";".join(sorted(process))] + [""] * n + [""]


COMMON = ("layer_height", "initial_layer_print_height", "wall_loops", "top_shell_layers", "bottom_shell_layers",
          "sparse_infill_density", "sparse_infill_pattern", "enable_support", "support_type", "support_threshold_angle",
          "brim_type", "brim_width", "seam_position", "print_settings_id", "filament_settings_id")
SETTINGS = "Metadata/project_settings.config"


def project_settings(path: str | Path) -> dict[str, Any]:
    """The process settings stored in a Creality Print project."""
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            return json.loads(z.read(SETTINGS))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise ProjectError(f"{path} isn't a readable Creality Print project: {exc}") from exc


def patch_settings(src: str | Path, out: str | Path, process: dict[str, Any], replace: bool = False) -> dict[str, Any]:
    """Copy the project to `out` with `process` written into its settings; every other entry (objects,
    plates, colours, part placement) is copied as it is. Returns {key: [old, new]}."""
    import zipfile
    src, out = Path(src).resolve(), Path(out).resolve()
    if src == out and not replace:
        raise ProjectError("--out must be a new file (or pass --replace when the caller keeps a backup)")
    cfg = project_settings(src)
    before = {k: cfg.get(k) for k in process}
    for k, v in process.items():
        if k not in cfg:
            raise ProjectError(f"unknown Creality setting '{k}'")
        v = str(v)
        cfg[k] = [v] * len(cfg[k]) if isinstance(cfg[k], list) else v
    diff = cfg.get("different_settings_to_system")
    if isinstance(diff, list) and diff:                # keep the keys already marked as changed
        diff[0] = ";".join(sorted(set(filter(None, str(diff[0]).split(";"))) | set(process)))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = json.dumps(cfg, indent=4).encode("utf-8") if info.filename == SETTINGS else zin.read(info.filename)
            zout.writestr(info, data)
    tmp.replace(out)
    return {k: [before[k], cfg[k]] for k in process}


def _place(objects: list[PrintObject], cfg: dict[str, Any]) -> list[tuple[float, float]]:
    """Explicit positions, else rows that wrap: left to right, rows stacked from the front of the bed, the
    whole block centred, nothing on the prime tower area. A ProjectError says how many fit if they don't."""
    pts = [tuple(map(float, p.split("x"))) for p in cfg.get("printable_area", ["0x0", "260x0", "260x260", "0x260"])]
    bx1, by1 = max(p[0] for p in pts), max(p[1] for p in pts)
    sizes = []
    for o in objects:
        lo, hi = _bounds(o)
        sizes.append((hi[0] - lo[0], hi[1] - lo[1]))
    gap, margin = 10.0, 5.0
    tx, ty, th = PRIME_TOWER

    def clear(px: float, py: float, w: float, d: float) -> bool:
        inside = px - w / 2 >= 0 and px + w / 2 <= bx1 and py - d / 2 >= 0 and py + d / 2 <= by1
        return inside and not (abs(px - tx) < w / 2 + th and abs(py - ty) < d / 2 + th)

    # shelf packing of the auto-placed objects in a frame at the origin, then the block is centred
    auto = [i for i, o in enumerate(objects) if o.position is None]
    spots: dict[int, tuple[float, float]] = {}
    width = bx1 - 2 * margin
    x = y = row_d = 0.0
    for i in auto:
        w, d = sizes[i]
        if w > width or d > by1 - 2 * margin:
            raise ProjectError(f"'{objects[i].name}' ({w:.0f} x {d:.0f} mm) does not fit on the {bx1:.0f} x {by1:.0f} bed")
        if x and x + w > width:
            x, y, row_d = 0.0, y + row_d + gap, 0.0
        spots[i] = (x + w / 2, y + d / 2)
        x += w + gap
        row_d = max(row_d, d)
    if auto:
        bw = max(spots[i][0] + sizes[i][0] / 2 for i in auto)
        bd = max(spots[i][1] + sizes[i][1] / 2 for i in auto)
        ox = (bx1 - bw) / 2
        oy = max(margin, min((by1 - bd) / 2 - 10, by1 - margin - bd))   # a little to the front, as before
        # rows that reach the prime tower: start the block lower if there is room, else it can't fit
        for start in (oy, margin):
            if all(clear(ox + spots[i][0], start + spots[i][1], *sizes[i]) for i in auto):
                oy = start
                break
        spots = {i: (round(ox + sx, 3), round(oy + sy, 3)) for i, (sx, sy) in spots.items()}
    out = []
    for i, (o, (w, d)) in enumerate(zip(objects, sizes, strict=True)):
        px, py = o.position if o.position is not None else spots[i]
        out.append((px, py))
        if not (px - w / 2 >= 0 and px + w / 2 <= bx1 and py - d / 2 >= 0 and py + d / 2 <= by1):
            fit = sum(1 for k in auto if k in spots and clear(*spots[k], *sizes[k]))
            more = f"; {fit} of {len(auto)} fit on one plate, use fewer copies" if o.position is None else " there"
            raise ProjectError(f"'{o.name}' ({w:.0f} x {d:.0f} mm) does not fit on the {bx1:.0f} x {by1:.0f} bed{more}")
        if abs(px - tx) < w / 2 + th and abs(py - ty) < d / 2 + th:
            fit = sum(1 for k in auto if clear(*spots[k], *sizes[k]))
            more = f"; {fit} of {len(auto)} fit on one plate, use fewer copies" if o.position is None else ""
            raise ProjectError(f"'{o.name}' overlaps the prime tower area at ({tx:g}, {ty:g}){more}")
    return out


def _bounds(o: PrintObject) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    bs = [p.mesh.bounds() for p in o.parts]
    return (tuple(min(b[0][i] for b in bs) for i in range(3)), tuple(max(b[1][i] for b in bs) for i in range(3)))  # type: ignore[return-value]


def _mesh_xml(oid: int, m: Mesh) -> str:
    verts = "\n".join(f'     <vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>' for x, y, z in m.vertices)
    tris = "\n".join(f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in m.faces)
    return (f'  <object id="{oid}" p:UUID="{uuid.uuid4()}" type="model">\n   <mesh>\n    <vertices>\n{verts}\n'
            f'    </vertices>\n    <triangles>\n{tris}\n    </triangles>\n   </mesh>\n  </object>\n')


def build_files(project: Project, cfg: dict[str, Any], today: str | None = None) -> dict[str, str]:
    """All the files of the 3MF, as {zip path: text}; ``cfg`` is modified in place."""
    if not project.objects:
        raise ProjectError("a project needs at least one object")
    n = len(cfg["filament_colour"])
    for o in project.objects:
        if not o.parts:
            raise ProjectError(f"object '{o.name}' has no parts")
        for p in o.parts:
            if not 1 <= p.extruder <= n:
                raise ProjectError(f"'{o.name}': extruder {p.extruder} does not exist (the template has {n} slots)")
    apply_process(cfg, project.process)
    if project.flush_scale:
        m = [float(x) for x in cfg["flush_volumes_matrix"]]
        for (a, b), k in project.flush_scale.items():
            i = (a - 1) * n + (b - 1)  # row = from, column = to
            m[i] = round(m[i] * k)
        cfg["flush_volumes_matrix"] = [f"{x:g}" for x in m]

    today = today or time.strftime("%Y-%m-%d")
    app = cfg.get("version", "7.3.3.6461")
    positions = _place(project.objects, cfg)
    files: dict[str, str] = {}
    main_objs, items, settings_objs, plate_insts, assemble, rels = [], [], [], [], [], []
    pid = 0
    for k, (o, (x, y)) in enumerate(zip(project.objects, positions, strict=True), start=1):
        lo, hi = _bounds(o)
        h = hi[2] - lo[2]
        shift = (-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -(lo[2] + hi[2]) / 2)  # same shift for every part
        path = f"3D/Objects/object_{k}.model"
        body, comps, part_cfg = [], [], []
        for p in o.parts:
            pid += 1
            body.append(_mesh_xml(pid, p.mesh.translated(*shift)))
            comps.append(f'    <component p:path="/{path}" objectid="{pid}" p:UUID="{uuid.uuid4()}" '
                         'transform="1 0 0 0 1 0 0 0 1 0 0 0"/>')
            part_cfg.append(f'    <part id="{pid}" subtype="normal_part">\n'
                            f'      <metadata key="name" value={quoteattr(p.name or o.name)}/>\n'
                            f'      <metadata key="matrix" value="{IDENTITY_4}"/>\n'
                            f'      <metadata key="extruder" value="{p.extruder}"/>\n'
                            '      <mesh_stat edges_fixed="0" degenerate_facets="0" facets_removed="0" '
                            'facets_reversed="0" backwards_edges="0"/>\n    </part>\n')
        files[path] = (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" {NS}>\n'
                       ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n'
                       + "".join(body) + ' </resources>\n <build/>\n</model>\n')
        rels.append(f' <Relationship Target="/{path}" Id="rel-{k}" Type="{REL_TYPE}"/>')
        oid = 100 + k
        main_objs.append(f'  <object id="{oid}" p:UUID="{uuid.uuid4()}" type="model">\n   <components>\n'
                         + "\n".join(comps) + '\n   </components>\n  </object>')
        tf = f"1 0 0 0 1 0 0 0 1 {x:g} {y:g} {h / 2:.6f}"
        items.append(f'  <item objectid="{oid}" p:UUID="{uuid.uuid4()}" transform="{tf}" printable="1"/>')
        settings_objs.append(f'  <object id="{oid}">\n    <metadata key="name" value={quoteattr(o.name)}/>\n'
                             f'    <metadata key="extruder" value="{o.parts[0].extruder}"/>\n'
                             + "".join(part_cfg) + '  </object>\n')
        plate_insts.append(f'    <model_instance>\n      <metadata key="object_id" value="{oid}"/>\n'
                           f'      <metadata key="instance_id" value="0"/>\n'
                           f'      <metadata key="identify_id" value="{200 + k}"/>\n    </model_instance>\n')
        assemble.append(f'   <assemble_item object_id="{oid}" instance_id="0" transform="{tf}" offset="0 0 0" />\n')

    title = project.title or ", ".join(o.name for o in project.objects)
    meta = "".join(f' <metadata name="{k}">{_xml_text(v)}</metadata>\n' for k, v in (
        ("Application", f"Creality_Print V{app} Release"), ("BambuStudio:3mfVersion", "1"), ("CreationDate", today),
        ("ModificationDate", today), ("Title", title)))
    head = f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" {NS}>\n'
    files["3D/3dmodel.model"] = (head + meta + ' <resources>\n' + "\n".join(main_objs) + '\n </resources>\n'
                                 f' <build p:UUID="{uuid.uuid4()}">\n' + "\n".join(items) + '\n </build>\n</model>\n')
    rel_head = '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    files["3D/_rels/3dmodel.model.rels"] = rel_head + "\n".join(rels) + "\n</Relationships>\n"
    files["_rels/.rels"] = (rel_head + f' <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="{REL_TYPE}"/>\n'
                            '</Relationships>\n')
    files["[Content_Types].xml"] = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
        ' <Default Extension="png" ContentType="image/png"/>\n'
        ' <Default Extension="gcode" ContentType="text/x.gcode"/>\n</Types>\n')
    files["Metadata/model_settings.config"] = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n' + "".join(settings_objs)
        + '  <plate>\n    <metadata key="plater_id" value="1"/>\n    <metadata key="plater_name" value=""/>\n'
        '    <metadata key="locked" value="false"/>\n' + "".join(plate_insts) + '  </plate>\n'
        '  <assemble>\n' + "".join(assemble) + '  </assemble>\n</config>\n')
    files["Metadata/project_settings.config"] = json.dumps(cfg, indent=4)
    files["Metadata/creality.config"] = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n'
        '    <metadata key="Company" value="Creality"/>\n    <metadata key="Application" value="Creality_Print"/>\n'
        f'    <metadata key="AppVersion" value="{app}"/>\n    <metadata key="AppStage" value="Release"/>\n'
        '    <metadata key="FileVersion" value="1.0"/>\n    <metadata key="FileType" value="Undefined"/>\n'
        f'    <metadata key="CreationDate" value="{today}"/>\n</config>\n')
    return files


def _xml_text(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


ORDER = ("[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model", "3D/_rels/3dmodel.model.rels")


def write_project(out: str | Path, project: Project, template: str | Path | None = None,
                  today: str | None = None) -> dict[str, Any]:
    """Write the project 3MF to ``out`` and return the settings JSON it contains."""
    cfg = load_template(template)
    files = build_files(project, cfg, today)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ORDER:
            z.writestr(name, files.pop(name))
        for name, data in files.items():
            z.writestr(name, data)
    return cfg
