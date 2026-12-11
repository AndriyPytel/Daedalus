"""
The scan of flat Tykha becomes the plan of a flat: the numbers are the ones the laser table of the accuracy check is held to.
"""
import json
import os

import pytest

from core import scan

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scans", "tykha-2026-12-11.json")


@pytest.fixture(scope="module")
def tykha():
    with open(PATH) as handle:
        return json.load(handle)


@pytest.fixture(scope="module")
def flat(tykha):
    return scan.plan(tykha)


def test_the_flat_has_every_door_and_window_and_one_room_per_scanned_room(flat):
    assert len(flat["doors"]) == 4
    assert len(flat["windows"]) == 9
    assert len(flat["passages"]) == 2
    assert [room["name"] for room in flat["rooms"]] == ["bedroom", "livingRoom + kitchen", "bathroom", "bathroom", "livingRoom"]


def test_faces_of_one_partition_from_two_rooms_become_one_wall(tykha, flat):
    assert len(tykha["walls"]) == 28
    assert len(flat["walls"]) == 23
    assert sorted(len(wall["ids"]) for wall in flat["walls"] if len(wall["ids"]) > 1) == [2, 2, 2, 3]


def test_every_opening_belongs_to_a_wall_and_sits_on_its_line(flat):
    for item in flat["doors"] + flat["windows"]:
        wall = flat["walls"][item["wall"]]
        line = wall["b"] - wall["a"]
        cross = (item["center"] - wall["a"])[0] * line[1] - (item["center"] - wall["a"])[1] * line[0]
        assert abs(cross) / (line @ line) ** 0.5 < 1e-6


@pytest.mark.parametrize("version", [None, 1, 3])
def test_a_scan_of_another_version_is_refused_by_name(tykha, version):
    with pytest.raises(scan.UnsupportedScan, match="unsupported scan version"):
        scan.plan({**tykha, "version": version})
