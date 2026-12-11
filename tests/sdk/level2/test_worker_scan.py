"""
Level 2 -- the real worker process given the scan of flat Tykha as its `scan.json` attachment answers with a FreeCAD checkpoint that reopens with the flat's walls, and never asks a model.
"""
import base64
import json
import os
import subprocess
import sys

import pytest

from core.arch import arch_type

pytestmark = pytest.mark.freecad

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scans", "tykha-2026-12-11.json")


def test_the_worker_turns_the_scan_into_a_checkpoint_that_reopens(tmp_path):
    import FreeCAD

    scan = base64.b64encode(open(PATH, "rb").read()).decode()
    send = {"op": "send", "prompt": "Import the scan", "scan": True, "attachments": [{"name": "scan.json", "content": scan}]}
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    done = subprocess.run([sys.executable, "-m", "service.worker"], input=json.dumps(send) + "\n", env=env,
                          capture_output=True, text=True, timeout=240)
    lines = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    assert [line["op"] for line in lines if line["op"] in ("done", "error")] == ["done"], lines
    checkpoint = next(line for line in lines if line["op"] == "blob" and line["kind"] == "checkpoint")
    assert not [line for line in lines if line["op"] == "event" and line["kind"] == "cost"]
    path = tmp_path / checkpoint["name"]
    path.write_bytes(base64.b64decode(checkpoint["content"]))
    reopened = FreeCAD.openDocument(str(path))
    of = lambda kind: [o for o in reopened.Objects if arch_type(o) == kind]
    assert len(of("Wall")) == 12 and 100.0 in {wall.Width.Value for wall in of("Wall")}
    assert len([o for o in of("Window") if o.IfcType == "Door"]) == 4
    assert len([o for o in of("Window") if o.IfcType == "Window"]) == 9
    assert len([o for o in of("Window") if o.IfcType == "Opening Element"]) == 2
    assert len(of("Space")) == 5 and reopened.Dimensions.TypeId == "Spreadsheet::Sheet"
    FreeCAD.closeDocument(reopened.Name)
