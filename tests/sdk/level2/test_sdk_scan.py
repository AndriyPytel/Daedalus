"""
Level 2 -- `Client.import_scan` turns the scan of flat Tykha into a Document the Arch workbench reads, with no model asked.
"""
import json
import os

import pytest

from core.arch import arch_type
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
    assert len(of(client, "Window")) == 13
    assert sorted(space.Label.rstrip("0123456789") for space in of(client, "Space")) == sorted(
        ["bedroom", "livingRoom + kitchen", "bathroom", "bathroom", "livingRoom"])


def test_every_door_and_window_cuts_the_wall_that_hosts_it(client):
    hosted = [obj for obj in of(client, "Window") if obj.Hosts]
    assert len(hosted) == 13
    assert all(obj.Shape.isValid() for obj in of(client, "Wall"))
    assert any(obj.Shape.Volume < obj.Base.Shape.Length * obj.Height.Value * obj.Width.Value - 1 for obj in of(client, "Wall"))


def test_the_checkpoint_reopens_with_the_same_walls(client, tmp_path):
    import FreeCAD

    path = str(tmp_path / "flat.FCStd")
    client.document.saveCopy(path)
    reopened = FreeCAD.openDocument(path)
    assert len([o for o in reopened.Objects if arch_type(o) == "Wall"]) == 23
    FreeCAD.closeDocument(reopened.Name)
