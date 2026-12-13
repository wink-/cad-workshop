# Stairs, decks, porches and guards

These entries belong in the `design.toml` of an `architecture` project. Dimensions are millimeters, Z is up, X is east and Y is north. The examples use the two levels in the [garage study](../examples/architecture/garage.toml). Choose unique IDs. Edit existing rows in that example to avoid duplicate components.

## Straight stairs

```toml
[[stairs]]
id = "main-stair"
level = "ground"
to = "loft"
start = [5700, 1700]
direction = "north"
width = 1120
treads = 17
going = 270
landing = 1200
handrail_height = 920
guard_height = 1050
material = "timber"
```

Face uphill. `start` is the **front left corner of the first tread**. Width extends to your right. Choose `north`, `east`, `south` or `west`. The `to` floor must be the next higher level. Each tread advances by `going`. The landing floor supplies the final step.

For a 3048 mm climb, 17 treads create 18 equal rises of about 169.33 mm. The 4590 mm run ends at Y = 6290. At the default 50 mm post width, 1120 mm overall leaves 1020 mm between handrails. The floor cut spans X = 5660–6860 and Y = 1660–6290. It leaves a 40 mm gap along both sides and at the foot. Three guard runs surround that cut on the loft, leaving the approach open at the top.

- The default `landing` reserves 1200 mm of existing floor before and after the flight. Keep both areas clear. Check door swings and the approach route separately.
- Defaults include 38 mm treads, 18 mm riser boards, two notched side stringers and two sloping rails 920 mm above the line through the tread fronts. The upper slab edge completes the final rise. If a gap remains beneath that edge, a closing riser fills it.
- `stairs.csv` records the first tread's **front midpoint** for section placement, overall width, clear width, rise, run and opening coordinates. `levels.csv` deducts the opening from the upper floor area.

## Exterior platforms

A deck has a platform and guards. A covered porch adds two outer posts, a support beam and a sloping roof. The porch below uses the east wall of the sample, with the entry centered at Y = 8900.

```toml
[[porches]]
id = "east-porch"
level = "ground"
edge = 2
offset = 7200
span = 3400
depth = 2200
gate = 1200
slab = 150
roof_height = 2750
roof_depth = 100
pitch = 2

[[decks]]
id = "rear"
level = "ground"
edge = 3
offset = 500
span = 4200
depth = 2400
```

Count `edge` from one in the counterclockwise level outline. `offset` starts at the first vertex of that directed edge. `span` follows the edge, and `depth` extends outward to the right. The platform must fit along one edge. The optional `drop` lowers the platform below the finished level. It defaults to zero. `slab` defaults to the host floor zone depth. Review interference with projecting foundations after any change.

The three exposed edges receive guards. `gate` leaves a centered clear gap on the outside edge. It defaults to zero for continuous protection. **The opening has no gate leaf or exterior stairs.** Check fall protection, steps and the actual grade before selecting an opening.

For a porch, `roof_height` measures to the high roof surface from the platform, `roof_depth` is vertical thickness, and `pitch` is fall per 12 horizontal units. At the defaults above, the outside beam leaves about 2133 mm beneath it. The roof stops at the platform perimeter. The optional `roof_material` defaults to `roofing`. `platforms.csv` lists each footprint, roof elevations, sloped area and beam headroom. Model the wall door separately under `[[openings]]`.

## Additional guards

```toml
[[railings]]
id = "gallery"
level = "loft"
start = [900, 3000]
end = [2500, 4200]
height = 1050
material = "timber"
```

An extra straight guard uses centerline endpoints on an interior slab, including diagonal runs. Its default `height` is 1050 mm above finished floor. For automatic stair and platform guards use `guard_height`. All assemblies accept `material`, defaulting to `timber`.

The modeled guard includes square posts, a 50 mm cap and inset 12 mm panels. `railings.csv` gives post and panel counts, top centerline endpoints and actual rail lengths including slope. Panel gaps, material specifications, anchorage and graspability need review.

## Check before use

Run `cad build NAME` and `cad validate NAME`. Inspect the upper floor cut in plan, the stair section, the roof connection and the assembly in `model.html`. Review the opening and guard schedules together. A clear solid intersection check cannot establish safe access or structural capacity. Platform supports to grade, anchors, connections, bracing, drainage, flashing, loads, headroom, egress and local requirements remain subject to site measurements and qualified review.
