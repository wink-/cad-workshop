# System components and mounting interfaces

[systems.toml](../library/catalog/systems.toml) contains 49 offline references in six categories. Each quantity counts one piece. The rows describe nominal interfaces for early layout. Keep the selected drawing revision, measured sample dimensions, tolerance stack and clearances in the project brief. A value absent from a row is unknown.

## Choose a record

| Category | Example ID | Useful dimensions |
|---|---|---|
| Extrusion | `extrusion-8020-20-2040` | 20 × 40 mm cross section and six open slots |
| Plumbing | `copper-l-1-2-in` | 15.875 mm OD, 13.843 mm ID, 1.016 mm wall |
| Plumbing | `tee-equal-nps-2` | 60.3 mm pipe end OD, 128 mm run between faces |
| Electrical | `box-square-4-deep` | 101.6 mm square trade size, 53.975 mm nominal depth |
| Electrical | `toggle-spdt-mini` | 6 mm nominal panel hole |
| Motor | `stepper-nema17-38` | 42.3 mm square body, 38 mm long, 5 mm D shaft |
| Servo | `feetech-fs90` | Supplier size 23.2 × 12.5 × 22 mm |
| Electronics | `adafruit-feather-rp2040` | 51 × 23 × 7.5 mm board assembly reference |

### Extrusions

Take width and depth in the cross section normal to the rail. Specify the required cut length independently. The eight [80/20 profiles](https://8020.net/20-2040.html) span metric 20, 30 and 40 series plus fractional 10 series. Fractional 1010 measures 25.4 mm square. The slot count and outer dimensions alone cannot establish nut compatibility. Check slot opening, undercut, center bore and end fasteners against the exact profile drawing. Confirm any end machining and cut allowances with the supplier.

### Plumbing

The eight Type L rows use the [Copper Development Association A4015 handbook](https://copper.org/resource-library/a4015-copper-tube-handbook/), section 13.2.2. Convert nominal outside diameter, wall and inside diameter from inches at 25.4 mm/in. For example, a half-inch tube has 0.625 in outside diameter. Subtract twice the wall to cross-check the reported bore. Measure at several angles to catch ovality. Obtain the actual fitting socket depth and insertion allowance before calculating cut lengths.

The six ASME B16.9 butt-weld fitting references use a **different sizing system**. Match the nominal pipe size and end OD. The theoretical intersection of the pipe axes defines each center-to-end distance. Extend the centerlines to locate that intersection on 45° elbows. A tee has two equal run offsets and a perpendicular branch offset. Outside curvature, wall schedule, inside diameter, joint preparation and assembly gaps remain open. A nominal 1 in Type L tube has 28.575 mm OD while an NPS 1 elbow has 33.4 mm end OD. They are incompatible direct interfaces. The library makes no fluid, pressure, temperature or service approval.

### Electrical

The five US metal box records use NFPA 70 Table 314.16(A) trade designations as layout references. Width and height describe the nominal front face. Depth extends behind that face. The octagonal box uses a bounding square. Account for external clamps, mounting brackets, the chosen cover, plaster ring and wall finish. Check the actual entry holes, connector clearances, cable bends and device screw pattern. Use the box markings and applicable code for box fill and installation review. The trade envelope cannot establish usable volume.

The IEC 60715 TH 35 rail records give the transverse width and stand-off height. Confirm material, clip engagement, lip dimensions and the rail's hole pattern. The five Adafruit switch and jack listings distinguish panel holes, plug sizes and body dimensions, while `paddle-switch-15a-dual` provides a nominal envelope and cord clearance for an external 15A dual-outlet paddle safety switch. The 2.1 mm jack value describes a mating plug interface. Determine its panel opening separately. Check rear terminals, gaskets, washers, manufacturer hole patterns and actuation clearance before drilling or releasing a panel.

### Motors, servos and boards

- The five SOYO stepper listings use [Pololu specification tables](https://www.pololu.com/product/2267/specs). Width and height describe the mounting face. Body length excludes the shaft. Measure the boss, bolt pattern, shaft flat and projection before drawing the bracket or hub. The phase current is a catalog rating. For item 2267 the detailed table gives 1.68 A and the listing title rounds to 1.7 A.
- The five FEETECH entries preserve the [supplier's size order](https://www.pololu.com/product/2818/specs) as length, width and height. Check the actual case orientation, ears, mounting holes, spline and output center. FS90 is positional. FS90R and FT90R rotate continuously. Reserve motion and cable space separately. Lead length alone cannot determine the usable reach.
- The four [Adafruit controller boards](https://www.adafruit.com/product/4884) use published product dimensions. Measure from the board edges to the mounting holes and connectors. Allow for plugs, header stacks, solder joints, switch access and underside insulation.

## Provenance and limits

Each of the 27 product rows links to its supplier listing and carries the supplier's item code. The remaining 22 rows are generic dimensional references. Product availability, prices and revisions can change. Standards references identify the dimension family and do not establish conformance. These records contain selected facts and workshop notes without supplier drawings or models. No physical sample was measured.
