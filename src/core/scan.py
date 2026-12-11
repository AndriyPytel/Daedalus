"""
A RoomPlan scan (an encoded `CapturedStructure`, version 2, metres, y up) becomes a one-storey flat of Arch objects with no model involved, every dimension of which lives in the Spreadsheet `Dimensions`.
`plan` reads the JSON into millimetres in FreeCAD's frame, turns the flat so its longest wall runs along X, merges the faces of one wall (less than `FACE_GAP` apart, `CLUSTER` of one line) and joins wall ends within `JOIN` of the wall they meet; a wall off the axes by more than `ANGLE_TOL` degrees stays a free wall with its own start, angle and length cells, joined to nothing.
A wall's length is a constant cell on a spanning tree of the plan and a difference of gridline cells elsewhere, so editing a constant cell moves the walls joined to it and keeps every corner closed; each Space is its own floor and recuts its outline from the wall footprints on every recompute, `SPACE_THICKNESS` thick so that IFC still exports it.
"""
import functools
import math

import numpy

from core import furniture
from service.scan_format import VERSIONS

WALL_THICKNESS = 100.0
FACE_GAP = 0.5
JOIN = 300.0
CLUSTER = 100.0
ANGLE_TOL = 5.0
STUB = 1000.0
MIN_ROOM_AREA = 5e5
SPACE_THICKNESS = 1.0
FOOTPRINT_MARGIN = 2.0
LOW_COLOUR = (1.0, 0.0, 0.0)
OPENINGS = (("doors", "door"), ("windows", "window"), ("passages", "opening"))
PRESETS = {"doors": "Simple door", "windows": "Open 1-pane", "passages": "Opening only"}
IFC_TYPES = {"doors": "Door", "windows": "Window", "passages": "Opening Element"}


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
            "width": width * 1000.0, "height": height * 1000.0, "depth": item["dimensions"][2] * 1000.0,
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


def _turn(angle):
    c, s = math.cos(angle), math.sin(angle)
    return numpy.array([[c, s], [-s, c]])


def _tilt(d):
    return math.degrees(math.atan2(min(abs(d[0]), abs(d[1])), max(abs(d[0]), abs(d[1]))))


def _free_wall(wall, turn):
    a, b = turn @ wall["a"], turn @ wall["b"]
    d = b - a
    return {**{k: v for k, v in wall.items() if k not in ("a", "b")}, "axis": "t", "x": float(round(a[0])), "y": float(round(a[1])), "angle": round(math.degrees(math.atan2(d[1], d[0])) % 360, 1),
            "length": float(round(numpy.linalg.norm(d))), "ends": [None, None], "driven": False, "unit": d / numpy.linalg.norm(d)}


def _axis_wall(wall, turn):
    a, b = turn @ wall["a"], turn @ wall["b"]
    d = b - a
    axis = "h" if abs(d[0]) >= abs(d[1]) else "v"
    along, cross = (0, 1) if axis == "h" else (1, 0)
    return {**wall, "axis": axis, "lo": min(a[along], b[along]), "hi": max(a[along], b[along]),
            "cross": float((a[cross] + b[cross]) / 2)}


def _cluster(walls, key, tol):
    ordered = sorted(range(len(walls)), key=lambda i: walls[i][key])
    groups = []
    for index in ordered:
        if groups and walls[index][key] - walls[groups[-1][-1]][key] <= tol:
            groups[-1].append(index)
        else:
            groups.append([index])
    return groups


def _pieces_of_one_wall(walls):
    """*walls* with those of one axis, within `CLUSTER` of one line and no more than `JOIN` apart along it, made one wall."""
    walls = sorted(walls, key=lambda w: (w["axis"], w["cross"], w["lo"]))
    joined = []
    for wall in walls:
        for last in joined:
            if last["axis"] == wall["axis"] and abs(last["cross"] - wall["cross"]) <= CLUSTER and wall["lo"] - last["hi"] <= JOIN and last["lo"] - wall["hi"] <= JOIN:
                last.update(ids=last["ids"] + wall["ids"], lo=min(last["lo"], wall["lo"]), hi=max(last["hi"], wall["hi"]), height=max(last["height"], wall["height"]),
                            base=min(last["base"], wall["base"]), cross=(last["cross"] + wall["cross"]) / 2)
                break
        else:
            joined.append(dict(wall))
    return joined


def _absorbed(wall, walls):
    """Whether both ends of *wall* fall within `JOIN` of one line of walls across it: a return or jamb of that line, not a wall."""
    lines = []
    for at in (wall["lo"], wall["hi"]):
        near = [o for o in walls if o["axis"] != wall["axis"] and abs(o["cross"] - at) <= JOIN and o["lo"] - JOIN <= wall["cross"] <= o["hi"] + JOIN]
        if not near:
            return False
        lines.append(min(near, key=lambda o: abs(o["cross"] - at))["cross"])
    return abs(lines[0] - lines[1]) <= CLUSTER


def _tree(nodes, edges):
    """Spanning tree of *edges* (wall, a, b) over *nodes* (id -> value), longest walls first; returns the tree walls and, per node, the (parent, wall, sign) that gives its position."""
    parent = {n: n for n in nodes}

    def find(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    kept = []
    for wall, a, b in sorted(edges, key=lambda e: nodes[e[2]] - nodes[e[1]], reverse=True):
        if find(a) != find(b):
            parent[find(a)] = find(b)
            kept.append((wall, a, b))
    linked = {n: [] for n in nodes}
    for wall, a, b in kept:
        linked[a].append((b, wall, 1))
        linked[b].append((a, wall, -1))
    order, placed = [], set()
    for root in sorted(nodes, key=lambda n: nodes[n]):
        if root in placed:
            continue
        placed.add(root)
        order.append((root, None))
        queue = [root]
        while queue:
            node = queue.pop(0)
            for other, wall, sign in linked[node]:
                if other not in placed:
                    placed.add(other)
                    order.append((other, (node, wall, sign)))
                    queue.append(other)
    return {wall for wall, _, _ in kept}, order


def plan(scan):
    """The flat in millimetres: `walls` (`ids`, `axis` h, v or t for a free wall with `x`, `y`, `angle` instead of gridlines, `cross`, `a`, `b` gridline names, `thickness`, `height`, `base`, `driven`, `ends` of (wall, corner) or None), `grid` (gridline name, value, (from gridline, wall, sign) or None) in an order every line follows its parent, `doors`, `windows` and `passages` (`wall`, `width`, `height`, `sill`, `position` from the wall's `a` end) and `sections` (`label`, `point`)."""
    if scan.get("version") not in VERSIONS:
        raise UnsupportedScan("unsupported scan version %r; supported: %s" % (scan.get("version"), ", ".join(map(str, VERSIONS))))
    floor_y = min(_matrix(w["transform"])[1, 3] - w["dimensions"][1] / 2 for w in scan["walls"])
    raw = [_surface(w, floor_y) for w in scan["walls"]]
    groups = _groups(raw)
    merged = [_merged(group) for group in groups]
    lead = max(merged, key=lambda w: numpy.linalg.norm(w["b"] - w["a"]))
    direction = lead["b"] - lead["a"]
    turn = _turn(math.atan2(direction[1], direction[0]))
    tilted = [w for w in merged if _tilt(turn @ (w["b"] - w["a"])) > ANGLE_TOL]
    free = [_free_wall(w, turn) for w in tilted]
    walls = [_axis_wall(w, turn) for w in merged if not any(w is t for t in tilted)]
    walls = _pieces_of_one_wall([w for w in walls if not _absorbed(w, walls)])
    host = {wall_id: index for index, wall in enumerate(walls + free) for wall_id in wall["ids"]}

    surfaces = {kind: [_surface(item, floor_y) for item in scan[kind]] for kind in ("doors", "windows", "openings")}
    for index, wall in enumerate(walls + free):
        depths = [s["depth"] for items in surfaces.values() for s in items if host[s["parent"]] == index]
        wall["thickness"] = float(round(max(depths))) if depths and max(depths) > 0 else WALL_THICKNESS

    cross_nodes = {}
    for axis, family in (("h", "y"), ("v", "x")):
        members = [i for i, w in enumerate(walls) if w["axis"] == axis]
        for number, group in enumerate(_cluster([walls[i] for i in members], "cross", CLUSTER), 1):
            name = "grid_%s_c%d_%s" % (family, number, axis)
            value = float(round(numpy.mean([walls[members[i]]["cross"] for i in group])))
            for i in group:
                walls[members[i]]["cross_node"] = name
            cross_nodes[name] = value
    nodes = dict(cross_nodes)
    loose = 0
    for index, wall in enumerate(walls):
        other_axis, family = ("v", "x") if wall["axis"] == "h" else ("h", "y")
        picks = []
        for at in (wall["lo"], wall["hi"]):
            best = None
            for j, other in enumerate(walls):
                if other["axis"] != other_axis:
                    continue
                at_other = nodes[other["cross_node"]]
                gap = abs(at_other - at)
                if (gap <= JOIN or gap <= STUB and wall["lo"] < at_other < wall["hi"] and other["lo"] + JOIN < wall["cross"] < other["hi"] - JOIN) and other["lo"] - JOIN <= wall["cross"] <= other["hi"] + JOIN and (best is None or gap < best[0]):
                    best = (gap, j)
            picks.append(best)
        if picks[0] and picks[1] and walls[picks[0][1]]["cross_node"] == walls[picks[1][1]]["cross_node"]:
            picks[int(picks[0][0] > picks[1][0])] = None
        ends = []
        for end, at, best in zip(("a_node", "b_node"), (wall["lo"], wall["hi"]), picks):
            if best is None:
                loose += 1
                wall[end] = "grid_%s_f%d" % (family, loose)
                nodes[wall[end]] = float(round(at))
                ends.append(None)
            else:
                other = walls[best[1]]
                wall[end] = other["cross_node"]
                corner = min(abs(other["lo"] - wall["cross"]), abs(other["hi"] - wall["cross"])) <= JOIN
                ends.append((best[1], bool(corner)))
        wall["ends"] = ends
    corners = [[end and end[1] for end in wall["ends"]] for wall in walls]
    for index, wall in enumerate(walls):
        wall["ends"] = [end and (end[0], wall["axis"] == "h" and (end[1] or any(other and other[0] == index and corners[end[0]][k] for k, other in enumerate(walls[end[0]]["ends"]))))
                        for end in wall["ends"]]
    for wall in walls:
        wall["a"], wall["b"], wall["cross"] = wall.pop("a_node"), wall.pop("b_node"), wall.pop("cross_node")

    driven, grid = set(), []
    for family in ("x", "y"):
        family_nodes = {n: v for n, v in nodes.items() if n.startswith("grid_%s_" % family)}
        edges = [(i, w["a"], w["b"]) for i, w in enumerate(walls) if w["a"] in family_nodes and w["a"] != w["b"]]
        tree, order = _tree(family_nodes, edges)
        driven |= {i for i, _, _ in edges} - tree
        grid += [(name, family_nodes[name], via) for name, via in order]
    names = {}
    counts = {"x": 0, "y": 0}
    for name, _, _ in grid:
        family = name.split("_")[1]
        counts[family] += 1
        names[name] = "grid_%s_%d" % (family, counts[family])
    for index, wall in enumerate(walls):
        for key in ("a", "b", "cross"):
            wall[key] = names[wall[key]]
        wall["driven"] = index in driven
    grid = [(names[n], v, None if via is None else (names[via[0]], via[1], via[2])) for n, v, via in grid]
    value = {name: v for name, v, _ in grid}
    for wall in walls:
        wall["length"] = value[wall["b"]] - value[wall["a"]]
    for wall in walls:
        wall["from"], wall["to"] = value[wall["a"]] - _extension(walls, wall, 0), value[wall["b"]] + _extension(walls, wall, 1)
    placed = [_rect(wall, value) for wall in walls]
    for index, wall in enumerate(free):
        free[index] = _clear_of(wall, placed)
        placed.append(_rect(free[index], value))
    walls = walls + free

    low = {item["identifier"] for kind in ("walls", "doors", "windows", "openings") for item in scan[kind] if "low" in item["confidence"]}
    for wall in walls:
        wall["low"] = bool(low & set(wall["ids"]))
    found = {"doors": [], "windows": [], "openings": []}
    for kind, items in surfaces.items():
        for s in items:
            index = host[s["parent"]]
            wall = walls[index]
            point = turn @ s["center"]
            if wall["axis"] == "t":
                at, start = (point - numpy.array([wall["x"], wall["y"]])) @ wall["unit"], 0.0
            else:
                at, start = point[0] if wall["axis"] == "h" else point[1], value[wall["a"]]
            found[kind].append({"wall": index, "width": float(round(s["width"])), "height": float(round(s["height"])),
                                "sill": float(round(s["base"])), "position": float(round(at - s["width"] / 2 - start)), "low": s["id"] in low})
    sections = [{"label": s["label"], "point": turn @ _plan_point(s["center"])} for s in scan["sections"]]
    return {"walls": walls, "grid": grid, "doors": found["doors"], "windows": found["windows"], "passages": found["openings"],
            "sections": sections, "objects": [_box(item, floor_y, turn) for item in scan["objects"]]}


def _box(item, floor_y, turn):
    m = _matrix(item["transform"])
    width, height, depth = (round(d * 1000.0) for d in item["dimensions"])
    unit = turn @ (_plan_point(m[:3, 0]) / 1000.0)
    angle = math.atan2(unit[1], unit[0])
    centre = turn @ _plan_point(m[:3, 3]) - _turn(-angle) @ numpy.array([width / 2, depth / 2])
    return {"category": next(iter(item["category"])), "length": float(width), "width": float(depth), "height": float(height),
            "x": float(round(centre[0])), "y": float(round(centre[1])), "z": float(round((m[1, 3] - item["dimensions"][1] / 2 - floor_y) * 1000.0)),
            "angle": round(math.degrees(angle), 1)}


def report(flat):
    """The surfaces of *flat* the scan was unsure of, by the name each has in the Document: `{"low_confidence": [{"name", "kind"}]}`."""
    named = [(wall, "Wall %d" % number, "wall") for number, wall in enumerate(flat["walls"], 1)]
    for kind, label in OPENINGS:
        named += [(item, "%s %d" % (label.capitalize(), number), label) for number, item in enumerate(flat[kind], 1)]
    return {"low_confidence": [{"name": name, "kind": kind} for item, name, kind in named if item["low"]]}


def _cell(row, column):
    return "%s%d" % ("ABCDEFG"[column], row)


def _sheet(document, flat):
    sheet = document.addObject("Spreadsheet::Sheet", "Dimensions")
    row = 1
    for column, title in enumerate(("Wall", "Length", "Thickness", "Height", "X", "Y", "Angle")):
        sheet.set(_cell(row, column), title)
    for number, wall in enumerate(flat["walls"], 1):
        row += 1
        sheet.set(_cell(row, 0), "Wall %d" % number)
        length = "=%s - %s" % (wall["b"], wall["a"]) if wall["driven"] else "%g" % wall["length"]
        cells = [("length", length), ("thickness", "%g" % wall["thickness"]), ("height", "%g" % wall["height"])]
        if wall["axis"] == "t":
            cells += [("x", "%g" % wall["x"]), ("y", "%g" % wall["y"]), ("angle", "%g deg" % wall["angle"])]
        for column, (field, value) in enumerate(cells, 1):
            sheet.set(_cell(row, column), value)
            sheet.setAlias(_cell(row, column), "wall_%d_%s" % (number, field))
    row += 2
    for column, title in enumerate(("Opening", "Width", "Height", "Sill", "Position")):
        sheet.set(_cell(row, column), title)
    for kind, label in OPENINGS:
        for number, item in enumerate(flat[kind], 1):
            row += 1
            sheet.set(_cell(row, 0), "%s %d" % (label.capitalize(), number))
            for column, field in enumerate(("width", "height", "sill", "position"), 1):
                sheet.set(_cell(row, column), "%g" % item[field])
                sheet.setAlias(_cell(row, column), "%s_%d_%s" % (label, number, field))
    row += 2
    for column, title in enumerate(("Gridline", "Position")):
        sheet.set(_cell(row, column), title)
    for name, value, via in flat["grid"]:
        row += 1
        sheet.set(_cell(row, 0), name)
        if via is None:
            sheet.set(_cell(row, 1), "%g" % value)
        else:
            parent, wall, sign = via
            sheet.set(_cell(row, 1), "=%s %s wall_%d_length" % (parent, "+" if sign > 0 else "-", wall + 1))
        sheet.setAlias(_cell(row, 1), name)
    return sheet


def _extension(walls, wall, end):
    """How far *wall* reaches past its gridline at *end*: half the thickness of the wall it meets outward at an L-corner it carries, back by as much where it butts against that wall."""
    joined = wall["ends"][end]
    if joined is None:
        return 0.0
    return walls[joined[0]]["thickness"] / 2 * (1 if joined[1] else -1)


def _rect(wall, value):
    """The footprint of *wall* as (centre, unit along, half length, half thickness)."""
    if wall["axis"] == "t":
        unit = numpy.array([math.cos(math.radians(wall["angle"])), math.sin(math.radians(wall["angle"]))])
        return numpy.array([wall["x"], wall["y"]]) + unit * wall["length"] / 2, unit, wall["length"] / 2, wall["thickness"] / 2
    middle, cross = (wall["from"] + wall["to"]) / 2, value[wall["cross"]]
    unit = numpy.array([1.0, 0.0]) if wall["axis"] == "h" else numpy.array([0.0, 1.0])
    return (numpy.array([middle, cross]) if wall["axis"] == "h" else numpy.array([cross, middle])), unit, (wall["to"] - wall["from"]) / 2, wall["thickness"] / 2


def _overlap(a, b):
    for unit in (a[1], numpy.array([-a[1][1], a[1][0]]), b[1], numpy.array([-b[1][1], b[1][0]])):
        reach = lambda r: abs(unit @ r[1]) * r[2] + abs(unit @ numpy.array([-r[1][1], r[1][0]])) * r[3]
        if abs((b[0] - a[0]) @ unit) >= reach(a) + reach(b) - 1e-6:
            return False
    return True


def _distance(point, rect):
    offset = point - rect[0]
    return math.hypot(max(abs(offset @ rect[1]) - rect[2], 0), max(abs(offset @ numpy.array([-rect[1][1], rect[1][0]])) - rect[3], 0))


def _clear_of(wall, placed):
    """*wall* cut back, from the end nearer to each footprint in *placed* it overlaps, until no two walls share volume."""
    angle = math.radians(wall["angle"])
    unit = numpy.array([math.cos(angle), math.sin(angle)])
    start, length = numpy.array([wall["x"], wall["y"]]), wall["length"]
    while length > 50:
        cut = {**wall, "x": float(round(start[0])), "y": float(round(start[1])), "length": float(round(length))}
        rect = _rect(cut, None)
        hit = next((other for other in placed if _overlap(rect, other)), None)
        if hit is None:
            return cut
        if _distance(start, hit) <= _distance(start + unit * length, hit):
            start = start + unit
        length -= 1
    return wall


def _regions(walls):
    """The closed regions of the floor that the footprints of the Arch *walls*, each `FOOTPRINT_MARGIN` wider than the wall so that walls which only touch still close a region, leave free, as faces at z = 0, the open outside left out."""
    import FreeCAD
    import Part

    vector = FreeCAD.Vector
    footprints = []
    for wall in walls:
        half = (wall.Length.Value / 2 + FOOTPRINT_MARGIN, wall.Width.Value / 2 + FOOTPRINT_MARGIN)
        corners = [wall.Placement.Rotation.multVec(vector(x * half[0], y * half[1], 0)) + wall.Placement.Base for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        points = [vector(c.x, c.y, 0) for c in corners]
        footprints.append(Part.Face(Part.makePolygon(points + points[:1])))
    bound = Part.makeCompound(footprints).BoundBox
    x0, y0, x1, y1 = bound.XMin - 1000, bound.YMin - 1000, bound.XMax + 1000, bound.YMax + 1000
    points = [vector(x0, y0, 0), vector(x1, y0, 0), vector(x1, y1, 0), vector(x0, y1, 0)]
    outside = Part.Face(Part.makePolygon(points + points[:1]))
    return [face for face in outside.cut(footprints[0].fuse(footprints[1:])).Faces if face.BoundBox.XMin > x0 + 1 and face.Area >= MIN_ROOM_AREA]


@functools.cache
def _room_space_class():
    import ArchSpace

    class RoomSpace(ArchSpace._Space):
        """A Space that is its own floor: the free region of the plan holding `Seed`, among those the footprints of `Walls` enclose, recut on every recompute so that it follows its walls."""

        def __init__(self, obj):
            super().__init__(obj)
            obj.addProperty("App::PropertyLinkList", "Walls")
            obj.addProperty("App::PropertyVector", "Seed")

        def getShape(self, obj):
            import FreeCAD

            seed = FreeCAD.Vector(obj.Seed.x, obj.Seed.y, 0)
            face = next(f for f in _regions(obj.Walls) if f.isInside(seed, 1e-6, True))
            self.applyShape(obj, face.extrude(FreeCAD.Vector(0, 0, SPACE_THICKNESS)), obj.Placement)
            obj.Area = obj.HorizontalArea = face.Area

    return RoomSpace


def __getattr__(name):
    if name == "RoomSpace":
        return _room_space_class()
    raise AttributeError(name)


def _rooms(document, flat, walls):
    import Arch
    import FreeCAD

    vector = FreeCAD.Vector
    spaces = []
    for face in _regions(walls):
        inside = [s for s in flat["sections"] if face.isInside(vector(s["point"][0], s["point"][1], 0), 1e-6, True)]
        if not inside:
            continue
        space = Arch.makeSpace()
        space.Proxy = _room_space_class()(space)
        space.Label = " + ".join(s["label"] for s in inside)
        space.Walls = walls
        space.Seed = vector(inside[0]["point"][0], inside[0]["point"][1], 0)
        spaces.append(space)
    return spaces


def _existing(document, flat):
    import Arch
    import FreeCAD

    group = document.addObject("App::DocumentObjectGroup", "Existing")
    for item in flat["objects"]:
        base = document.addObject("Part::Box", "Box")
        base.Length, base.Width, base.Height = item["length"], item["width"], item["height"]
        base.Visibility = False
        obj = Arch.makeEquipment(base, name=item["category"])
        obj.IfcType = "Furniture"
        obj.addProperty("App::PropertyString", "Source", "Provenance")
        obj.Source = furniture.PARAMETRIC
        obj.Placement = FreeCAD.Placement(FreeCAD.Vector(item["x"], item["y"], item["z"]), FreeCAD.Rotation(FreeCAD.Vector(0, 0, 1), item["angle"]))
        group.addObject(obj)
    return group


def build(document, flat):
    """Make *flat* (from `plan`) in *document* and hand the Level back."""
    import Arch
    import FreeCAD

    vector = FreeCAD.Vector
    site, building, level = Arch.makeSite(), Arch.makeBuilding(), Arch.makeFloor()
    _sheet(document, flat)
    document.recompute()
    sheet = lambda alias: "Dimensions." + alias

    def reach(wall, end):
        joined = wall["ends"][end]
        return "(%s%s / 2)" % ("" if joined[1] else "-", sheet("wall_%d_thickness" % (joined[0] + 1))) if joined else "0"

    flagged = Arch.makeMaterial("Low confidence", color=LOW_COLOUR)
    flagged.Visibility = document.getObject("MaterialContainer").Visibility = False
    walls = []
    for number, wall in enumerate(flat["walls"], 1):
        obj = Arch.makeWall(None, length=1000, width=wall["thickness"], height=wall["height"], align="Center")
        obj.Label = "Wall %d" % number
        if wall["low"]:
            obj.Material = flagged
        obj.Placement = FreeCAD.Placement(vector(0, 0, wall["base"]), FreeCAD.Rotation(vector(0, 0, 1), 90 if wall["axis"] == "v" else 0))
        obj.setExpression("Width", sheet("wall_%d_thickness" % number))
        obj.setExpression("Height", sheet("wall_%d_height" % number))
        walls.append(obj)
        if wall["axis"] == "t":
            half = "%s / 2" % sheet("wall_%d_length" % number)
            angle = sheet("wall_%d_angle" % number)
            obj.setExpression("Length", sheet("wall_%d_length" % number))
            obj.setExpression("Placement.Rotation.Angle", angle)
            obj.setExpression("Placement.Base.x", "%s + %s * cos(%s)" % (sheet("wall_%d_x" % number), half, angle))
            obj.setExpression("Placement.Base.y", "%s + %s * sin(%s)" % (sheet("wall_%d_y" % number), half, angle))
            continue
        before, after = reach(wall, 0), reach(wall, 1)
        along = "(%s - %s + %s + %s) / 2" % (sheet(wall["a"]), before, sheet(wall["b"]), after)
        cross = sheet(wall["cross"])
        obj.setExpression("Length", "%s + %s + %s" % (sheet("wall_%d_length" % number), before, after))
        obj.setExpression("Placement.Base.x", along if wall["axis"] == "h" else cross)
        obj.setExpression("Placement.Base.y", cross if wall["axis"] == "h" else along)

    openings = []
    for kind, label in OPENINGS:
        for number, item in enumerate(flat[kind], 1):
            wall = flat["walls"][item["wall"]]
            theta = math.radians(wall["angle"]) if wall["axis"] == "t" else (0 if wall["axis"] == "h" else math.pi / 2)
            x = vector(math.cos(theta), math.sin(theta), 0)
            up = vector(0, 0, 1)
            rotation = FreeCAD.Rotation(x, up, x.cross(up), "ZXY")
            side = rotation.multVec(up)
            obj = Arch.makeWindowPreset(PRESETS[kind], item["width"], item["height"], 50, 100, 100, 50, 50, 0, 0,
                                        placement=FreeCAD.Placement(vector(0, 0, 0), rotation))
            obj.IfcType = IFC_TYPES[kind]
            obj.Label = "%s %d" % (label.capitalize(), number)
            if item["low"]:
                obj.Material = flagged
            obj.Base.Visibility = False
            key = lambda field: sheet("%s_%d_%s" % (label, number, field))
            thickness = sheet("wall_%d_thickness" % (item["wall"] + 1))
            if wall["axis"] == "t":
                sign = round(side.y * math.cos(theta) - side.x * math.sin(theta))
                angle, number = sheet("wall_%d_angle" % (item["wall"] + 1)), item["wall"] + 1
                obj.Base.setExpression("Placement.Base.x", "%s + %s * cos(%s) - (%d) * sin(%s) * %s / 2" % (sheet("wall_%d_x" % number), key("position"), angle, sign, angle, thickness))
                obj.Base.setExpression("Placement.Base.y", "%s + %s * sin(%s) + (%d) * cos(%s) * %s / 2" % (sheet("wall_%d_y" % number), key("position"), angle, sign, angle, thickness))
            else:
                start = "%s + %s" % (sheet(wall["a"]), key("position"))
                near = "%s + %s" % (sheet(wall["cross"]), "(%d) * %s / 2" % (round(side.y if wall["axis"] == "h" else side.x), thickness))
                obj.Base.setExpression("Placement.Base.x", start if wall["axis"] == "h" else near)
                obj.Base.setExpression("Placement.Base.y", near if wall["axis"] == "h" else start)
            obj.Base.setExpression("Placement.Base.z", key("sill"))
            obj.setExpression("Width", key("width"))
            obj.setExpression("Height", key("height"))
            obj.Hosts = [walls[item["wall"]]]
            openings.append(obj)
    document.recompute()
    level.Group = walls + openings + _rooms(document, flat, walls) + [_existing(document, flat)]
    building.Group = [level]
    site.Group = [building]
    document.recompute()
    return level
