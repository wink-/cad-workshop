# Rebuild a flat part from STL or a footprint from a phone scan

Use `capture stl` for a closed solid with a repeated cross section. Use `capture cloud` for a single outline sampled by a depth sensor. Both produce an editable `projects/NAME/design.toml` with ordered XY vertices, a thickness and, where supported, circular through holes.

Keep originals on private storage. A phone scan may include people, nearby objects or details of a home. Crop to the intended object and level the scan in a local tool such as CloudCompare before importing. Use a new project name for each capture. On Windows replace `./cad` with `.\cad.cmd`.

## Recover a plate from STL

```sh
./cad capture stl bracket ./plate.stl --units mm
./cad capture-check bracket
```

STL carries no reliable unit declaration. Choose `mm`, `in` or `m` based on the export settings, then confirm one known length. The default cut is halfway along Z. The importer checks for one connected, consistently wound, watertight triangle shell. It intersects each triangle with the cutting plane and joins the resulting segments into a closed section. Each interior loop must pass a circular fit check to become a through hole. Slots and internal polygon cutouts need separate modeling.

For stepped or sloped shapes choose an explicit working section. If the base of a stepped plate runs from Z = 0 to 6 mm, a cut at Z = 3 mm avoids the upper steps.

```sh
./cad capture stl base ./stepped.stl --units mm --slice-mm 3 --thickness-mm 6
```

This produces **one repeated section**. Pockets, bosses, chamfers, draft and changing cross sections are lost. A cut at a horizontal facet or a cut containing several disconnected islands is rejected. Isolate the part or pick a nearby section.

Check the trace in `evidence.json`. The `constant_section` flag checks cap placement, side directions, opening count and section volume. Compare `mesh_volume_mm3`, `profile_volume_mm3` and `volume_delta_percent` before measured overrides or model scaling. `section_fit_error_mm` estimates the departure of the fitted boundary and hole walls from the cut mesh. A matching volume alone cannot demonstrate dimensional accuracy.

## Obtain a footprint from a phone scan

Export XYZ, CSV or PLY with a known unit and vertical axis. For a level room scan recorded in metres, a slice at 1.2 m can avoid furniture near the floor. For example, a 20 mm half-width accepts points at heights 1.18–1.22 m.

```sh
./cad capture cloud room-model ./room.ply --units m --axis z --slice-mm 1200 --tolerance-mm 20 --thickness-mm 150 --scale 0.02
```

Here the assumed full-size extrusion is 150 mm, producing a 3 mm base at 1:50. Replace that assumption with your intended depth. `--scale` multiplies all dimensions **after** measurements. A 5 m width becomes 100 mm. Without a slice all heights project together. Without a thickness override the importer uses the full cleaned scan span along the axis, even when a slice is selected. A span no greater than twice the tolerance gets an explicitly flagged 3 mm placeholder before scaling.

The importer rejects isolated points by neighbour spacing and estimates a single concave outline. Missing surfaces and separate objects can become artificial connecting edges. Holes, room partitions and wall thicknesses are not inferred from a point cloud. Compare the outline to the original scan, especially alcoves, corners and occluded edges. The trace reports removed points, sample spacing and the maximum and 95th percentile distance from 512 sampled outline positions to the nearest retained projected point. These distances describe sample coverage. They cannot establish scanner precision.

## Carry measured dimensions into the model

Review `projects/NAME/references/capture/index.html` and the adjacent `evidence.json`. The geometry under `trace` describes the input before overrides. For STL, holes are numbered from one in ascending center X, then Y order. Confirm hole identity in the trace before entering a measurement.

For example, if a caliper confirms a 6.5 mm plate and the first hole is 8.1 mm across, save the following as `measured.toml`.

```toml
[measured]
thickness_mm = 6.5
hole_1_diameter_mm = 8.1
```

Run `./cad capture stl measured-plate ./plate.stl --units mm --measurements measured.toml`. Use one thickness source per command. The comparison records inferred, measured and scaled dimensions separately.

## Coordinates and limits

| `--axis` | Model X, Y | Depth and `--slice-mm` |
| --- | --- | --- |
| `z` (default) | source X, Y | source Z |
| `x` | source Y, Z | source X |
| `y` | source Z, X | source Y |

Slice coordinates are absolute millimeters in the selected source axis, including for input in metres or inches. The default `--tolerance-mm 0.25` controls allowable fitting deviation for STL, and outline simplification and slice half-width for clouds. Increase it for sparse, noisy scans only after checking the smallest detail you need.

- STL accepts binary or conventional ASCII facet records, up to 500,000 triangles.
- XYZ and CSV accept the first three numeric columns or a header containing `x`, `y` and `z` in any order. PLY 1.0 accepts ASCII, little-endian or big-endian binary scalar vertex properties. Vertices must come first. Colours, normals and trailing faces are ignored.
- The spatial reader accepts files up to 128 MiB and clouds up to two million points. Large projections are deterministically sampled to at most 100,000 points for fitting. Profiles support 512 exterior vertices and 96 circular holes. Use a smaller crop when the fit becomes too complex.

Review the capture evidence, profile drawing and 3D preview. Verify an independent length, thickness, holes and critical clearances with measurements. Edit the profile in `design.toml` and run `cad build NAME` and `cad validate NAME` after changes. Printer constraints still apply. No scanner, slicer or printer connection is required.
