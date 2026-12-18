"""A four-platform parallel linkage. Example sizes in inches, never measured stock."""

from .motion import check, scalar
from ..parts.catalog import require

DEFAULTS = dict(
    rail=72,
    station_1=1.75,
    station_2=24,
    station_3=48,
    station_4=70.25,
    arm=18,
    drop=9,
    deck_width=28.5,
    deck_depth=21.75,
    fixed_depth=23.75,
    deck_shift=2,
    sheet=0.75,
    post=28,
    foot=23.875,
    brace=9.25,
    beam=34.5,
    caster_rise=4.25,
    rail_thickness=1.375,
    tool_length=14,
    tool_width=22,
    tool_height=16,
    tool_center=12.25,
)
IN = 25.4


def mm(data):
    return [round(v * IN, 7) for v in data]


def folding(values=None):
    require(
        values is None or isinstance(values, dict) and values.keys() <= DEFAULTS.keys(),
        "Unknown folding parameter.",
    )
    d = DEFAULTS | (values or {})
    for k, v in d.items():
        require(
            scalar(v, 500) > 0 or (k == "deck_shift" and v == 0),
            "Check lengths in inches.",
        )
    stations = [d[f"station_{i}"] for i in range(1, 5)]
    require(
        all(b - a > 3.5 for a, b in zip(stations, stations[1:]))
        and stations[-1] < d["rail"],
        "Check pivot ordering and rail length.",
    )
    p = [v - stations[1] for v in stations]
    width = d["deck_width"]
    w = width / 2
    post = d["beam"] / 2
    arm = d["arm"]
    a = d["rail_thickness"]
    s = d["sheet"]
    base = d["caster_rise"] + 1.5
    h = base + d["post"] + 3.5 + s
    axes = [(1.75, h - s - d["drop"] - 1.75), (arm - 1.75, h - s - 1.75)]
    joints = [dict(id="fixed", type="fixed")]
    parts = []
    constraints = []

    def board(name, group, low, size, joint="fixed", color="#dcac75", **opts):
        parts.append(
            dict(
                id=name,
                group=group,
                joint=joint,
                color=color,
                center=mm([x + y / 2 for x, y in zip(low, size)]),
                size=mm(size),
                **opts,
            )
        )

    bore = 0.40625
    for k, (x, z) in enumerate(axes):
        joints.append(
            dict(id=f"link{k}", type="hinge", pivot=mm([x, 0, z]), degrees=90)
        )
    for i, delta in enumerate(p):
        top = h + delta
        joint = "fixed" if i == 1 else f"tray{i + 1}"
        if i != 1:
            x, z = axes[0]
            joints.append(
                dict(
                    id=joint,
                    type="parallel",
                    pivot=mm([x, 0, z]),
                    follower=mm([x, 0, z + delta]),
                    degrees=90,
                )
            )
        for k, (x, z) in enumerate(axes):
            constraints.append(dict(a=joint, b=f"link{k}", point=mm([x, 0, z + delta])))
        board(
            f"deck{i + 1}",
            "decks",
            [0 if i == 0 else -d["deck_shift"], -w, top - s],
            [d["fixed_depth"] if i == 1 else d["deck_depth"], width, s],
            joint,
            "#efcf96",
        )
        for side in ("front", "rear"):
            y = -w if side == "front" else w - 1.5
            board(
                f"arm{i + 1}-{side}",
                "arms",
                [0, y, top - s - 3.5],
                [arm, 1.5, 3.5],
                joint,
                holes=[mm([arm / 2 - 1.75, 0, bore])],
            )
            board(
                f"drop{i + 1}-{side}",
                "returns",
                [0, y, top - s - 3.5 - d["drop"]],
                [3.5, 1.5, d["drop"]],
                joint,
                holes=[mm([0, 1.75 - d["drop"] / 2, bore])],
            )
    for sign, side in ((-1, "front"), (1, "rear")):

        def lateral(start, size=1.5):
            return start if sign == 1 else -start - size

        for k, (x, z) in enumerate(axes):
            board(
                f"{side}-link{k}",
                f"rail{k}",
                [x - 1.75, lateral(w + 0.0625, a), z - stations[1]],
                [3.5, a, d["rail"]],
                f"link{k}",
                "#af7545",
                holes=[mm([0, hole - d["rail"] / 2, bore]) for hole in stations],
                recess=[sign, 25.4, 12.7],
            )
        y = lateral(post - 1.5)
        leg = axes[0][1] + 1.75
        board(
            side + "-leg",
            "legs",
            [0, y, p[-1]],
            [3.5, 1.5, leg],
            "tray4",
            holes=[mm([0, leg / 2 - 1.75, bore])],
        )
        start = 3.5 + (d["brace"] - d["foot"]) / 2
        board(
            side + "-runner",
            "runners",
            [start, lateral(post), base],
            [d["foot"], 1.5, 3.5],
        )
        for k, x in enumerate((0, 3.5 + d["brace"])):
            board(f"{side}-post{k}", "posts", [x, y, base], [3.5, 1.5, d["post"]])
        for k, (x, L) in enumerate(
            [(start, -start), (3.5, d["brace"]), (7 + d["brace"], -start)]
        ):
            board(f"{side}-filler{k}", "fillers", [x, y, base], [L, 1.5, 3.5])
        board(
            side + "-brace",
            "braces",
            [3.5, y, base + d["post"] - 5],
            [d["brace"], 1.5, 3.5],
        )
        for k, x in enumerate((start + 1.75, start + d["foot"] - 1.75)):
            cy = sign * (post - 0.25)
            board(
                f"{side}-wheel{k}",
                "wheels",
                [x - 1.5, cy - 0.6, 0],
                [3, 1.2, 3],
                color="#364550",
                kind="wheel",
            )
            board(
                f"{side}-mount{k}",
                "mounts",
                [x - 1, cy - 1, 3],
                [2, 2, d["caster_rise"] - 3],
                color="#697a89",
            )
    for k, x in enumerate((start, start + d["foot"] - 3.5)):
        board(
            f"tie{k}",
            "ties",
            [x, -post - 1.5, d["caster_rise"]],
            [3.5, post * 2 + 3, 1.5],
        )
    board(
        "saddle",
        "saddle",
        [3.5, -post, base + d["post"] - 1.5],
        [d["brace"], 2 * post, 1.5],
    )
    board(
        "planer",
        "planer",
        [d["tool_center"] - d["tool_length"] / 2, -d["tool_width"] / 2, h],
        [d["tool_length"], d["tool_width"], d["tool_height"]],
        color="#ed8619",
        role="prop",
    )
    return check(dict(joints=joints, parts=parts, constraints=constraints, floor=0))


def sample():
    """Small editable example with a linked slide and hinge."""
    return dict(
        joints=[
            dict(id="track", type="slider", travel=[240, 0, 0]),
            dict(id="door", parent="track", type="hinge", pivot=[0, 0, 20], degrees=90),
        ],
        parts=[
            dict(id="foot", joint="ground", center=[190, 0, 5], size=[440, 100, 10]),
            dict(
                id="carriage",
                joint="track",
                center=[60, 0, 15],
                size=[120, 50, 10],
                color="#5f8798",
            ),
            dict(id="leaf", joint="door", center=[80, 0, 25], size=[160, 40, 10]),
        ],
    )
