"""
A RoomPlan scan (an encoded `CapturedStructure`, version 2, metres, y up) turned into the Arch objects of a one-storey flat, with no model involved.

`plan` reads the JSON into millimetres in FreeCAD's frame (X = scan x, Y = minus scan z, Z up from the lowest wall base) and `build` makes Site, Building, Level, Walls, Doors, Windows and one Space per entry of `rooms`.
RoomPlan walls have no thickness, so every wall gets `WALL_THICKNESS`; walls of one direction less than `FACE_GAP` apart that overlap by more than half the shorter are two faces of one partition and become one wall; `openings` (passages with no door leaf) are cut through their wall as Windows of preset "Opening only".
"""
import numpy

from service.scan_format import VERSIONS

WALL_THICKNESS = 100.0
FACE_GAP = 0.5


class UnsupportedScan(ValueError):
    pass


def _matrix(values):
    return numpy.array(values, dtype=float).reshape(4, 4).T


def _plan_point(point):
    return numpy.array([point[0] * 1000.0, -point[2] * 1000.0])


def _surface(item, floor_y):
    m = _matrix(item["transform"])
    width, height = item["dimensions"][0], item["dimensions"][1]
    return {"id": item["identifier"], "parent": item["parentIdentifier"],
            "center": _plan_point(m[:3, 3]), "direction": _plan_point(m[:3, 0]) / 1000.0,
            "width": width * 1000.0, "height": height * 1000.0,
            "base": (m[1, 3] - height / 2 - floor_y) * 1000.0}


def _along(wall, point):
    return float((point - wall["center"]) @ wall["direction"])


def _faces_of_one_partition(a, b):
    if abs(a["direction"] @ b["direction"]) < 0.99:
        return False
    normal = numpy.array([-a["direction"][1], a["direction"][0]])
    if abs((b["center"] - a["center"]) @ normal) >= FACE_GAP * 1000.0:
        return False
    reach = abs(b["width"] / 2)
    low = max(-a["width"] / 2, _along(a, b["center"]) - reach)
    high = min(a["width"] / 2, _along(a, b["center"]) + reach)
    return high - low > min(a["width"], b["width"]) / 2


def _merged(group):
    lead = max(group, key=lambda wall: wall["width"])
    direction = lead["direction"]
    normal = numpy.array([-direction[1], direction[0]])
    offset = numpy.mean([(wall["center"] - lead["center"]) @ normal for wall in group])
    spans = [(_along(lead, wall["center"]) - abs(wall["width"] / 2), _along(lead, wall["center"]) + abs(wall["width"] / 2))
             for wall in group]
    start, end = min(s for s, _ in spans), max(e for _, e in spans)
    origin = lead["center"] + normal * offset
    return {"ids": [wall["id"] for wall in group], "a": origin + direction * start, "b": origin + direction * end,
            "height": max(wall["height"] for wall in group), "base": min(wall["base"] for wall in group)}


def _groups(walls):
    groups = []
    for wall in walls:
        touching = [group for group in groups if any(_faces_of_one_partition(member, wall) or _faces_of_one_partition(wall, member)
                                                     for member in group)]
        for group in touching:
            groups.remove(group)
        groups.append(sum(touching, []) + [wall])
    return groups


def plan(scan):
    """The flat in millimetres: `walls` (`ids`, `a`, `b`, `height`, `base`), `doors`, `windows` and `passages` (`wall` index, `center`, `width`, `height`, `sill`) and `rooms` (`name`, `corners`, `height`)."""
    if scan.get("version") not in VERSIONS:
        raise UnsupportedScan("unsupported scan version %r; supported: %s" % (scan.get("version"), ", ".join(map(str, VERSIONS))))
    floor_y = min(_matrix(w["transform"])[1, 3] - w["dimensions"][1] / 2 for w in scan["walls"])
    raw = [_surface(w, floor_y) for w in scan["walls"]]
    walls = [_merged(group) for group in _groups(raw)]
    host = {wall_id: index for index, wall in enumerate(walls) for wall_id in wall["ids"]}

    def openings(items):
        found = []
        for item in items:
            surface = _surface(item, floor_y)
            wall = walls[host[surface["parent"]]]
            line = wall["b"] - wall["a"]
            along = ((surface["center"] - wall["a"]) @ line) / (line @ line)
            found.append({"wall": host[surface["parent"]], "center": wall["a"] + line * along,
                          "width": surface["width"], "height": surface["height"], "sill": surface["base"]})
        return found

    top = max(wall["height"] for wall in walls)
    rooms = []
    for room in scan["rooms"]:
        corners = _matrix(room["floors"][0]["transform"]) @ numpy.array([[c[0], c[1], 0.0, 1.0] for c in room["floors"][0]["polygonCorners"]]).T
        rooms.append({"name": " + ".join(section["label"] for section in room["sections"]),
                      "corners": [_plan_point(point) for point in corners[:3].T], "height": top})
    return {"walls": walls, "doors": openings(scan["doors"]), "windows": openings(scan["windows"]),
            "passages": openings(scan["openings"]), "rooms": rooms}


def build(document, flat):
    """Make *flat* (from `plan`) in *document* and hand the Level back."""
    import Arch
    import Draft
    import FreeCAD
    import Part

    vector = FreeCAD.Vector
    site, building, level = Arch.makeSite(), Arch.makeBuilding(), Arch.makeFloor()
    walls = [Arch.makeWall(Draft.makeLine(vector(w["a"][0], w["a"][1], w["base"]), vector(w["b"][0], w["b"][1], w["base"])),
                           width=WALL_THICKNESS, height=w["height"], align="Center") for w in flat["walls"]]
    document.recompute()

    def opening(item, kind, preset):
        wall = flat["walls"][item["wall"]]
        direction = (wall["b"] - wall["a"]) / numpy.linalg.norm(wall["b"] - wall["a"])
        x, up = vector(direction[0], direction[1], 0), vector(0, 0, 1)
        rotation = FreeCAD.Rotation(x, up, x.cross(up), "ZXY")
        base = vector(item["center"][0], item["center"][1], item["sill"]) - x * (item["width"] / 2) + rotation.multVec(vector(0, 0, WALL_THICKNESS / 2))
        obj = Arch.makeWindowPreset(preset, item["width"], item["height"], 50, 100, 100, 50, 50, 0, 0,
                                    placement=FreeCAD.Placement(base, rotation))
        obj.IfcType = kind
        obj.Hosts = [walls[item["wall"]]]
        return obj

    doors = [opening(item, "Door", "Simple door") for item in flat["doors"]]
    windows = [opening(item, "Window", "Open 1-pane") for item in flat["windows"]]
    passages = [opening(item, "Opening Element", "Opening only") for item in flat["passages"]]
    spaces = []
    for room in flat["rooms"]:
        points = [vector(p[0], p[1], 0) for p in room["corners"]]
        face = Part.Face(Part.makePolygon(points + points[:1]))
        shape = document.addObject("Part::Feature", "Room")
        shape.Shape = face.extrude(vector(0, 0, room["height"]))
        space = Arch.makeSpace(shape)
        space.Label = room["name"]
        spaces.append(space)
    level.Group = walls + doors + windows + passages + spaces
    building.Group = [level]
    site.Group = [building]
    document.recompute()
    return level
