"""
Level 2 -- `Client.import_scan` turns each scan of flat Tykha into a joined floor plan whose every number is a cell of the Spreadsheet `Dimensions`, with no model asked.
"""
import itertools
import json
import math
import os

import numpy

import FreeCAD
import pytest

from core import scan
from core.arch import arch_type
from core.agent.domain import BIM
from core.kernel import Kernel
from core.llm import ScriptedLLMClient

pytestmark = pytest.mark.freecad

DIRECTORY = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scans")
SAMPLES = ["tykha-2026-12-11", "tykha-2026-12-11-one-pass", "tykha-2026-12-11-app-one-pass"]


class NoModel:
    def __getattr__(self, name):
        raise AssertionError("the importer asked the model: %s" % name)


def doubted(scanned):
    for kind in ("walls", "doors", "windows", "openings"):
        for item in scanned[kind][:1]:
            item["confidence"] = {"low": {}}
    return scanned


def load(name):
    with open(os.path.join(DIRECTORY, name + ".json")) as handle:
        return json.load(handle)


@pytest.fixture(scope="module", params=SAMPLES)
def imported(request):
    from sdk import NO_KERNEL, Client

    scanned = doubted(load(request.param))
    made = Client(kernel=NO_KERNEL, llm=NoModel())
    assert made.import_scan(scanned) == scan.report(scan.plan(scanned))
    made.scanned = scanned
    yield made, scan.plan(scanned)
    made.close()


def of(client, kind):
    return [obj for obj in client.document.Objects if arch_type(obj) == kind]


def cell(client, alias):
    return client.document.Dimensions.getCellFromAlias(alias)


def value(client, alias):
    return client.document.Dimensions.get(cell(client, alias))


def edit(client, alias, new):
    client.document.Dimensions.set(cell(client, alias), str(new))
    client.document.recompute()
    client.document.recompute()


def first_free(flat):
    return next(n for n, w in enumerate(flat["walls"], 1) if not w["driven"] and w["axis"] != "t")


def joined_pairs(flat):
    return {tuple(sorted((i, end[0]))) for i, wall in enumerate(flat["walls"]) for end in wall["ends"] if end}


def test_the_dimensions_sheet_holds_a_row_per_wall_door_window_and_opening(imported):
    client, flat = imported
    for number, wall in enumerate(flat["walls"], 1):
        assert value(client, "wall_%d_thickness" % number) == wall["thickness"]
        assert cell(client, "wall_%d_length" % number)
    for kind, label in scan.OPENINGS:
        for number, item in enumerate(flat[kind], 1):
            for field in ("width", "height", "sill", "position"):
                assert value(client, "%s_%d_%s" % (label, number, field)) == item[field]


def test_a_longer_wall_moves_the_walls_joined_to_it_and_the_corners_stay_closed(imported):
    client, flat = imported
    number = first_free(flat)
    walls = of(client, "Wall")
    before = walls[number - 1].Length.Value
    touching = {pair for pair in joined_pairs(flat) if walls[pair[0]].Shape.distToShape(walls[pair[1]].Shape)[0] < 1e-3}
    edit(client, "wall_%d_length" % number, flat["walls"][number - 1]["length"] + 300)
    assert walls[number - 1].Length.Value == pytest.approx(before + 300)
    assert len(touching) > len(joined_pairs(flat)) / 2
    for i, j in touching:
        assert walls[i].Shape.isValid() and walls[i].Shape.distToShape(walls[j].Shape)[0] < 1e-3, (i, j)


def test_a_wider_window_widens_the_window_and_the_hole_in_its_wall(imported):
    client, flat = imported
    item = flat["windows"][0]
    wall = of(client, "Wall")[item["wall"]]
    window = [o for o in of(client, "Window") if o.Label == "Window 1"][0]
    before = wall.Shape.Volume
    edit(client, "window_1_width", item["width"] + 200)
    assert window.Width.Value == item["width"] + 200
    assert before - wall.Shape.Volume == pytest.approx(200 * item["height"] * flat["walls"][item["wall"]]["thickness"], rel=1e-3)


def test_every_room_is_a_flat_space_named_by_its_section(imported):
    client, flat = imported
    spaces = of(client, "Space")
    assert all(s.Shape.BoundBox.ZLength <= scan.SPACE_THICKNESS and s.Area.Value == pytest.approx(s.Shape.Volume / scan.SPACE_THICKNESS) for s in spaces)
    assert {part for s in spaces for part in s.Label.rstrip("0123456789").split(" + ")} <= {s["label"] for s in flat["sections"]}


@pytest.mark.parametrize("name", SAMPLES[1:])
def test_the_one_pass_flat_has_one_space_per_section(name):
    from sdk import NO_KERNEL, Client

    made = Client(kernel=NO_KERNEL, llm=NoModel())
    made.import_scan(load(name))
    labels = sorted(s.Label for s in of(made, "Space"))
    made.close()
    assert labels == ["bathroom", "bedroom", "kitchen", "livingRoom"]


def test_a_wall_off_the_axes_is_built_at_its_own_angle(imported):
    client, flat = imported
    walls = of(client, "Wall")
    for number, wall in enumerate(flat["walls"], 1):
        if wall["axis"] == "t":
            direction = walls[number - 1].Placement.Rotation.multVec(FreeCAD.Vector(1, 0, 0))
            assert math.degrees(math.atan2(direction.y, direction.x)) % 360 == pytest.approx(wall["angle"], abs=0.1)
            assert walls[number - 1].Length.Value == wall["length"]


def test_the_spaces_follow_the_walls_when_a_length_cell_is_edited(imported):
    client, flat = imported
    number = first_free(flat)
    before = sum(s.Area.Value for s in of(client, "Space"))
    edit(client, "wall_%d_length" % number, flat["walls"][number - 1]["length"] + 700)
    spaces = of(client, "Space")
    assert sum(s.Area.Value for s in spaces) != pytest.approx(before, rel=1e-3)
    for s in spaces:
        assert s.Area.Value == pytest.approx(s.Shape.Volume / scan.SPACE_THICKNESS)


def test_no_two_walls_share_volume(imported):
    client, _ = imported
    for a, b in itertools.combinations(of(client, "Wall"), 2):
        assert a.Shape.common(b.Shape).Volume < 1.0, (a.Label, b.Label)


def test_a_space_is_clear_of_the_walls_and_of_every_other_space(imported):
    client, _ = imported
    spaces, walls = of(client, "Space"), of(client, "Wall")
    for space in spaces:
        for other in walls + [o for o in spaces if o is not space]:
            assert space.Shape.common(other.Shape).Area < 1.0, (space.Label, other.Label)


def test_a_closed_region_that_no_section_falls_in_gets_no_space(imported):
    client, flat = imported
    regions = scan._regions(of(client, "Wall"))
    assert len(of(client, "Space")) == len([r for r in regions if any(r.isInside(FreeCAD.Vector(s["point"][0], s["point"][1], 0), 1e-6, True) for s in flat["sections"])])
    assert len(regions) >= len(of(client, "Space"))


def test_the_existing_group_holds_one_equipment_box_per_scanned_object_in_its_place(imported):
    client, flat = imported
    group = client.document.getObject("Existing")
    boxes = group.Group
    assert [arch_type(b) for b in boxes] == ["Equipment"] * len(flat["objects"])
    assert [b.Label.rstrip("0123456789") for b in boxes] == [o["category"] for o in flat["objects"]]
    assert {b.Source for b in boxes} == {"scanned"}
    for box, item in zip(boxes, flat["objects"]):
        assert box.Shape.Volume == pytest.approx(item["length"] * item["width"] * item["height"], rel=1e-6)
        assert box.Shape.BoundBox.ZMin == pytest.approx(item["z"], abs=1e-6)
    scanned = client.scanned
    centres = [b.Shape.CenterOfMass for b in boxes]
    metres = [numpy.array([o["transform"][12], o["transform"][14]]) * 1000.0 for o in scanned["objects"]]
    for i, j in itertools.combinations(range(len(boxes)), 2):
        assert math.dist(centres[i][:2], centres[j][:2]) == pytest.approx(float(numpy.linalg.norm(metres[i] - metres[j])), abs=2.0)


def test_low_confidence_surfaces_carry_the_flag_material_and_only_they_do(imported):
    client, flat = imported
    named = {x["name"] for x in scan.report(flat)["low_confidence"]}
    flagged = {o.Label for o in client.document.Objects if arch_type(o) in ("Wall", "Window") and getattr(o, "Material", None) is not None}
    assert flagged == named and named


def test_the_tree_shows_only_the_building_parts_and_the_sheet(imported):
    client, _ = imported
    shown = {arch_type(o) or o.TypeId for o in client.document.Objects if getattr(o, "Visibility", False)}
    assert shown <= {"Site", "BuildingPart", "Wall", "Window", "Space", "Equipment", "App::DocumentObjectGroup", "Spreadsheet::Sheet"}
    assert not [o for o in client.document.Objects if o.TypeId == "Sketcher::SketchObject" and o.Visibility]


def test_the_checkpoint_reopens_with_the_same_walls_and_sheet(imported, tmp_path):
    import FreeCAD

    client, flat = imported
    path = str(tmp_path / "scanned.FCStd")
    client.document.saveCopy(path)
    reopened = FreeCAD.openDocument(path)
    assert len([o for o in reopened.Objects if arch_type(o) == "Wall"]) == len(flat["walls"])
    assert reopened.Dimensions.TypeId == "Spreadsheet::Sheet"
    assert {arch_type(o) or o.TypeId for o in reopened.Objects if o.Visibility} <= {"Site", "BuildingPart", "Wall", "Window", "Space", "Equipment", "App::DocumentObjectGroup", "Spreadsheet::Sheet"}
    FreeCAD.closeDocument(reopened.Name)


def test_the_bim_agent_edits_the_saved_checkpoint_of_the_scan(tmp_path):
    import sdk

    made = sdk.Client(kernel=sdk.NO_KERNEL, llm=NoModel())
    made.import_scan(load(SAMPLES[0]))
    saved = made.save(str(tmp_path / "scanned.FCStd"))
    made.close()
    with Kernel(timeout=180) as kernel:
        llm = ScriptedLLMClient([
            json.dumps({"code": "import Arch\nsheet = doc.Dimensions\nsheet.set(sheet.getCellFromAlias('wall_1_thickness'), '200')\nslab = Arch.makeStructure(length=4000, width=3000, height=200)\nslab.IfcType = 'Slab'\nslab.Placement.Base = App.Vector(0, 0, -200)\nlevel = doc.getObjectsByLabel('Level')[0]\nlevel.addObject(slab)\ndoc.recompute()\ndoc.recompute()"}),
            json.dumps({"finish": "thickened one wall"})])
        editor = sdk.Client(document=saved, kernel=kernel, llm=llm)
        result = editor.agent("Make the first wall 200 mm thick.", domain=BIM, base=True)
        widths = {o.Width.Value for o in editor.document.Objects if arch_type(o) == "Wall"}
        editor.close()
    assert result.ok, result.reason
    assert 200.0 in widths
