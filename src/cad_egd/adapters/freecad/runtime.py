"""Finding FreeCAD's Python and running the worker under it.

FreeCAD ships its own Python (3.11 for FreeCAD 1.1) with ``FreeCAD``, ``Part``, ``Mesh`` and ``TechDraw``. The
package itself may run on any Python, so all FreeCAD work happens in a subprocess::

    <FreeCAD>/bin/python.exe  worker.py  <op>  <request.json>  <reply.json>

The interpreter is found from, in order: the ``CAD_EGD_FREECAD_PYTHON`` environment variable, then the newest
``C:\\Program Files\\FreeCAD*\\bin\\python.exe`` (Windows) or ``/usr/lib/freecad*/bin/python`` style installs.
"""

from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from ...core.adapter import CadError

ENV_VAR = "CAD_EGD_FREECAD_PYTHON"
WORKER = Path(__file__).with_name("worker.py")
DEFAULT_TIMEOUT = 300


def _version_key(path: str) -> tuple[int, ...]:
    m = re.search(r"FreeCAD[ _-]?(\d+(?:\.\d+)*)", path, flags=re.IGNORECASE)
    return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)


def candidates() -> list[str]:
    pats: list[str] = []
    if sys.platform == "win32":
        for root in {os.environ.get("ProgramFiles", r"C:\Program Files"), r"C:\Program Files"}:
            pats.append(os.path.join(root, "FreeCAD*", "bin", "python.exe"))
        pats.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "FreeCAD*", "bin", "python.exe"))
    else:
        pats += ["/usr/lib/freecad*/bin/python*", "/opt/freecad*/bin/python*",
                 "/Applications/FreeCAD*.app/Contents/Resources/bin/python"]
    found: list[str] = []
    for p in pats:
        found += [f for f in glob.glob(p) if os.path.isfile(f)]
    return sorted(set(found), key=_version_key, reverse=True)


def find_python(explicit: str | os.PathLike | None = None) -> Path | None:
    """FreeCAD's Python interpreter, or None when FreeCAD is not installed."""
    for c in (explicit, os.environ.get(ENV_VAR)):
        if c:
            p = Path(c)
            return p if p.is_file() else None
    found = candidates()
    return Path(found[0]) if found else None


def require_python(explicit: str | os.PathLike | None = None) -> Path:
    p = find_python(explicit)
    if p is None:
        raise CadError(f"FreeCAD not found: install FreeCAD 1.x or set {ENV_VAR} to its bin/python(.exe)")
    return p


def run(op: str, request: dict[str, Any], python: str | os.PathLike | None = None,
        timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Run one worker operation and return its JSON reply; raises ``CadError`` with FreeCAD's message on failure."""
    exe = require_python(python)
    with tempfile.TemporaryDirectory(prefix="cad-egd-fc-") as tmp:
        req, rep = Path(tmp) / "request.json", Path(tmp) / "reply.json"
        req.write_text(json.dumps(request), encoding="utf-8")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONNOUSERSITE="1")
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        try:
            proc = subprocess.run([str(exe), "-I", str(WORKER), op, str(req), str(rep)], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout, env=env, cwd=tmp)
        except subprocess.TimeoutExpired as exc:
            raise CadError(f"FreeCAD worker '{op}' timed out after {timeout} s") from exc
        if not rep.exists():
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-15:]
            raise CadError(f"FreeCAD worker '{op}' failed (exit {proc.returncode}):\n" + "\n".join(tail))
        reply = json.loads(rep.read_text(encoding="utf-8"))
    if not reply.get("ok"):
        raise CadError(f"FreeCAD worker '{op}': {reply.get('error', 'unknown error')}")
    return reply
