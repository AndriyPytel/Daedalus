"""
Level 2 -- `Client.import_scan` turns the scan of flat Tykha into a Document the Arch workbench reads, with no model asked.
"""
import json
import os

import pytest

from core.arch import arch_type
from core.agent.domain import BIM
from core.kernel import Kernel
from core.llm import ScriptedLLMClient

pytestmark = pytest.mark.freecad

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scans", "tykha-2026-12-11.json")


@pytest.fixture(scope="module")
def client():
    from sdk import NO_KERNEL, Client

    made = Client(kernel=NO_KERNEL, llm=ScriptedLLMClient([]))
    with open(PATH) as handle:
        made.import_scan(json.load(handle))
    yield made
    made.close()


def of(client, kind):
    return [obj for obj in client.document.Objects if arch_type(obj) == kind]


def test_the_document_holds_walls_of_100_mm_doors_windows_and_a_space_per_room(client):
    walls = of(client, "Wall")
    assert len(walls) == 23 and {wall.Width.Value for wall in walls} == {100.0}
    assert len(of(client, "Window")) == 15
    assert len([obj for obj in of(client, "Window") if obj.IfcType == "Opening Element"]) == 2
    assert sorted(space.Label.rstrip("0123456789") for space in of(client, "Space")) == sorted(
        ["bedroom", "livingRoom + kitchen", "bathroom", "bathroom", "livingRoom"])


def test_every_door_and_window_cuts_the_wall_that_hosts_it(client):
    hosted = [obj for obj in of(client, "Window") if obj.Hosts]
    assert len(hosted) == 15
    assert all(obj.Shape.isValid() for obj in of(client, "Wall"))
    assert any(obj.Shape.Volume < obj.Base.Shape.Length * obj.Height.Value * obj.Width.Value - 1 for obj in of(client, "Wall"))


def test_the_checkpoint_reopens_with_the_same_walls(client, tmp_path):
    import FreeCAD

    path = str(tmp_path / "flat.FCStd")
    client.document.saveCopy(path)
    reopened = FreeCAD.openDocument(path)
    assert len([o for o in reopened.Objects if arch_type(o) == "Wall"]) == 23
    FreeCAD.closeDocument(reopened.Name)


class NoModel:
    def __getattr__(self, name):
        raise AssertionError("the importer asked the model: %s" % name)


def test_building_the_flat_calls_no_model():
    from sdk import NO_KERNEL, Client

    made = Client(kernel=NO_KERNEL, llm=NoModel())
    with open(PATH) as handle:
        made.import_scan(json.load(handle))
    assert of(made, "Wall")
    made.close()


def test_the_bim_agent_edits_the_saved_checkpoint_of_the_scan(tmp_path):
    import sdk

    made = sdk.Client(kernel=sdk.NO_KERNEL, llm=NoModel())
    with open(PATH) as handle:
        made.import_scan(json.load(handle))
    saved = made.save(str(tmp_path / "scanned.FCStd"))
    made.close()
    with Kernel(timeout=180) as kernel:
        llm = ScriptedLLMClient([
            json.dumps({"code": "import Arch\nw = [o for o in doc.Objects if getattr(o, 'Proxy', None) and o.Proxy.Type == 'Wall'][0]\nw.Width = 200\nslab = Arch.makeStructure(length=4000, width=3000, height=200)\nslab.IfcType = 'Slab'\nslab.Placement.Base = App.Vector(0, 0, -200)\nlevel = doc.getObjectsByLabel('Level')[0]\nlevel.addObject(slab)\ndoc.recompute()\ndoc.recompute()"}),
            json.dumps({"finish": "thickened one wall"})])
        editor = sdk.Client(document=saved, kernel=kernel, llm=llm)
        result = editor.agent("Make the first wall 200 mm thick.", domain=BIM, base=True)
        widths = {o.Width.Value for o in editor.document.Objects if arch_type(o) == "Wall"}
        editor.close()
    assert result.ok, result.reason
    assert widths == {100.0, 200.0}
