"""
The scans of flat Tykha become one joined plan of axis-aligned walls whose every number is a Dimensions cell.
"""
import json
import os

import pytest

from core import scan

DIRECTORY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scans")
SAMPLES = ["tykha-2026-12-11", "tykha-2026-12-11-one-pass", "tykha-2026-12-11-app-one-pass"]
WALLS = {"tykha-2026-12-11": 12, "tykha-2026-12-11-one-pass": 12, "tykha-2026-12-11-app-one-pass": 15}


def load(name):
    with open(os.path.join(DIRECTORY, name + ".json")) as handle:
        return json.load(handle)


def doubted(scanned):
    """*scanned* with one wall, door, window and opening marked low: the samples hold no low surface."""
    for kind in ("walls", "doors", "windows", "openings"):
        for item in scanned[kind][:1]:
            item["confidence"] = {"low": {}}
    return scanned


@pytest.fixture(scope="module", params=SAMPLES)
def sample(request):
    scanned = doubted(load(request.param))
    return scanned, scan.plan(scanned)


def test_every_door_and_window_is_kept_with_its_size_and_place_along_its_wall(sample):
    scanned, flat = sample
    assert [len(flat["doors"]), len(flat["windows"]), len(flat["passages"])] == [len(scanned["doors"]), len(scanned["windows"]), len(scanned["openings"])]
    for item in flat["doors"] + flat["windows"] + flat["passages"]:
        wall = flat["walls"][item["wall"]]
        slack = max(w["thickness"] for w in flat["walls"]) / 2
        assert -slack <= item["position"] and item["position"] + item["width"] <= wall["length"] + slack


def test_pieces_of_one_physical_wall_come_in_as_one_wall(sample):
    scanned, flat = sample
    assert len(scanned["walls"]) > len(flat["walls"])
    assert max(len(wall["ids"]) for wall in flat["walls"]) >= 3


@pytest.mark.parametrize("name", SAMPLES)
def test_each_sample_pins_its_number_of_walls_after_merging(name):
    assert len(scan.plan(load(name))["walls"]) == WALLS[name]


def test_a_wall_off_the_axes_keeps_its_own_angle_and_has_no_gridlines():
    free = [w for w in scan.plan(load(SAMPLES[2]))["walls"] if w["axis"] == "t"]
    assert len(free) == 4
    assert all(w["ends"] == [None, None] and 5 < abs(w["angle"]) % 90 < 85 for w in free)


def test_every_wall_end_beside_another_wall_is_joined_and_all_walls_lie_on_the_axes(sample):
    _, flat = sample
    aligned = [w for w in flat["walls"] if w["axis"] != "t"]
    assert all(w["length"] > 0 for w in flat["walls"])
    for wall in aligned:
        for end, node in zip(wall["ends"], (wall["a"], wall["b"])):
            for other in aligned:
                if other["axis"] != wall["axis"] and other["cross"] == node:
                    assert end is not None


def test_a_wall_is_as_thick_as_the_deepest_door_in_it_else_100_mm(sample):
    scanned, flat = sample
    deep = {round(item["dimensions"][2] * 1000.0) for kind in ("doors", "openings") for item in scanned[kind]} - {0}
    assert {wall["thickness"] for wall in flat["walls"]} == {100.0} | deep


def test_the_sections_are_kept_by_name(sample):
    scanned, flat = sample
    assert [s["label"] for s in flat["sections"]] == [s["label"] for s in scanned["sections"]]


def test_every_scanned_object_is_a_box_of_its_category_and_size(sample):
    scanned, flat = sample
    assert [(b["category"], b["length"], b["width"], b["height"]) for b in flat["objects"]] == [
        (next(iter(o["category"])), *(round(d * 1000.0) for d in (o["dimensions"][0], o["dimensions"][2], o["dimensions"][1]))) for o in scanned["objects"]]


def test_the_report_names_exactly_the_surfaces_the_scan_marks_low(sample):
    scanned, flat = sample
    low = {i["identifier"] for k in ("walls", "doors", "windows", "openings") for i in scanned[k] if "low" in i["confidence"]}
    named = {x["name"] for x in scan.report(flat)["low_confidence"]}
    expected = {"Wall %d" % n for n, w in enumerate(flat["walls"], 1) if low & set(w["ids"])}
    for kind, label in scan.OPENINGS:
        source = scanned["openings" if kind == "passages" else kind]
        expected |= {"%s %d" % (label.capitalize(), n) for n, i in enumerate(source, 1) if i["identifier"] in low}
    assert named == expected and named


@pytest.mark.parametrize("version", [None, 1, 3])
def test_a_scan_of_another_version_is_refused_by_name(version):
    with pytest.raises(scan.UnsupportedScan, match="unsupported scan version"):
        scan.plan({**load(SAMPLES[0]), "version": version})
