"""Door connectivity on the plan's uncut room polygons, independent of labels."""

from collections import Counter, defaultdict, deque

from shapely import Point

from ..plans.model import EPS


def routes(plan):
    names = Counter(r.name for r in plan.rooms)
    # Use indices internally. Two bedrooms may have the same label.
    labels = ["Exterior"]
    for i, room in enumerate(plan.rooms, 1):
        name = room.name
        if names[name] > 1 or name in labels:
            name = f"{name} [{i}]"
        while name in labels:
            name += "*"
        labels.append(name)

    def side(door, sign):
        wall = door.wall
        p = Point(
            wall.at(door.offset + door.width / 2, sign * (wall.thickness / 2 + 2 * EPS))
        )
        if not plan.envelope.covers(p):
            return 0
        return next(
            (i for i, room in enumerate(plan.rooms, 1) if room.polygon.contains(p)),
            None,
        )

    graph = defaultdict(list)
    links = {}
    unknown = []
    for door in plan.openings:
        if door.kind != "door":
            continue
        a, b = side(door, 1), side(door, -1)
        if a is None or b is None or a == b:
            unknown.append(door.id)
            continue
        links[door.id] = [labels[a], labels[b]]
        graph[a].append((door.id, b))
        graph[b].append((door.id, a))
    paths = {0: [labels[0]]}
    queue = deque([0])
    while queue:
        i = queue.popleft()
        for door, j in graph[i]:
            if j not in paths:
                paths[j] = paths[i] + [door, labels[j]]
                queue.append(j)
    return {
        "room_labels": labels[1:],
        "doors": links,
        "routes": {labels[i]: path for i, path in paths.items() if i},
        "unreachable": [name for i, name in enumerate(labels) if i not in paths],
        "unresolved_doors": unknown,
    }


def from_source(data, paper, scale):
    from ..plans.model import parse

    return parse(
        {k: v for k, v in data.items() if k != "building"} | {"kind": "plan"},
        paper=paper,
        scale=scale,
    )
