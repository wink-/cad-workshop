# Two-day building energy study

Use this study to compare insulation, doors and outdoor air exchange on a checked [architecture model](architecture.md). It estimates hourly **sensible heat delivered**, **sensible heat removed** and **electricity consumed** on a cold day and a hot day. Both days use synthetic conditions. Keep them separate. A pair of extremes cannot predict annual use, bills or HVAC sizing.

## Run it

The standard installation includes the heat balance and generates an EnergyPlus input. Run a disposable two-storey garage example with `./cad example simulation --study energy`.

For your own model, start with a new project or use an existing architecture project whose latest build validates.

```sh
./cad new architecture my-garage
./cad build my-garage
./cad simulate my-garage --study energy --init
```

Adjust [the sample inputs](../examples/simulation/energy.toml) in `projects/my-garage/src/energy.toml`. Run the study and verify the saved result.

```sh
./cad simulate my-garage --study energy
./cad simulate my-garage --study energy --check
```

Open the reported HTML file. The orange and blue bars show thermal loads. The dark line includes electric equipment plus the electricity to deliver heating and cooling. A bar's height is an average over an hour. Its numerical value in kW also gives the energy in kWh for that one hour.

To compare a better overhead door, first save the winter heating result. Change only `overhead_door_u` from 2 to 1 in the study file and repeat the simulation. With the sample garage's 11.89 m² door and a 30 K difference, the independent balance should reduce heat delivered by about 8.56 kWh over the cold day. At heating COP 2.5 that saves about 3.42 kWh of electricity. If you change the architecture, rebuild before running the study.

## How the estimate works

Every level is conditioned independently, including the entire garage and loft in the example. Use this scenario only when conditioning all levels is appropriate. Check these assumptions before comparing options.

| Input | Interpretation |
|---|---|
| `winter_c`, `summer_c`, `soil_c` | Constant dry-bulb temperatures of −10 °C and 34 °C on separate 24-hour days, fixed soil at 12 °C by default |
| `heat_setpoint_c`, `cool_setpoint_c` | Continuous dual thermostats, default 20–24 °C |
| Six `*_u` values | Whole-assembly conductance including surface films in W/(m² K). Use values for the complete installed assembly |
| `air_changes_per_hour` | Constant outdoor air exchange. The independent balance uses air density 1.204 kg/m³ and specific heat 1006 J/(kg K) |
| `equipment_w_m2` | Electric load per net m² from 08:00 to 18:00. All of this becomes sensible heat inside |
| `heating_cop`, `cooling_cop` | Constant ratios of delivered or removed heat to electrical input |

The study rebuilds the envelope from the verified design snapshot. Each exterior wall's opaque area plus exterior rough opening areas must equal its full face. Interior doors and partitions contribute no exterior conductance. The upper storey includes the exposed slab edge. The lowest floor exchanges heat with soil. A flat ceiling closes each level, and only the area uncovered by the next floor exchanges heat with outdoors. Internal floors are adiabatic. Air volume uses the clear height and area inside the exterior walls, ignoring partition displacement. The equipment gain uses scheduled net area.

For each zone and hour the independent estimate uses two conductances in W/K. The outdoor term includes walls, doors, windows, exposed ceilings and air exchange. The soil term covers the lowest slab. With equipment power in watts, the calculation is

```text
H_out    = sum(U × area) + air_volume × ACH × 1.204 × 1006 / 3600
H_soil   = floor_U × ground_area
heat_W   = max(0, H_out × (T_heat − T_out) + H_soil × (T_heat − T_soil) − equipment_W)
cool_W   = max(0, H_out × (T_out − T_cool) + H_soil × (T_soil − T_cool) + equipment_W)
electric_W = heat_W / heating_COP + cool_W / cooling_COP + equipment_W
```

Sum the zones and divide watts by 1,000 for the one-hour kWh values. Neither method models sun, wind, door cycling, gable space, thermal bridges, ground storage, heat recovery, occupants, latent loads, hot water, fans or distribution losses. The steady-state method also omits thermal mass. Solar gains and humidity in particular can change cooling demand dramatically.

## Optional EnergyPlus simulation

Install the free [EnergyPlus 26.2 release](https://github.com/NatLabRockies/EnergyPlus/releases/tag/v26.2.0) for your OS and verify the download against its published digest. Keep its installation directory intact. Put `energyplus` on PATH or set `CAD_ENERGYPLUS` to the absolute path of its executable. For example, in a POSIX shell use `export CAD_ENERGYPLUS="/path/to/energyplus"`. In PowerShell use `$env:CAD_ENERGYPLUS = 'C:\path\to\energyplus.exe'`.

```sh
./cad example simulation --study energy --native
./cad simulate my-garage --study energy --native --json
```

Each run provides a standalone `model.idf`. The default targets 26.2 and the native adapter reads the installed version. The tested solver is 26.2.0. No weather file is required. To inspect full diagnostics, copy the IDF to an empty working directory and run `energyplus -d output model.idf` there. Keep generated logs separate from the checked study.

The IDF uses the actual exterior plan, one thermal zone per level, a ten-minute timestep, synthetic winter and summer design days and ideal sensible HVAC loads. Each wall combines its openings into one opaque surface with the same total conductance. Partially exposed ceiling conductance is distributed over its full plan area. The outdoor and soil boundaries prescribe temperature directly. The nominal interior film coefficient is 8 W/(m² K). Each equivalent 100 mm layer has resistance `1/U − 1/8`, density 650 kg/m³ and specific heat 900 J/(kg K). Fully adiabatic surfaces use a nominal layer resistance of 1 m² K/W. Storage, interior radiation and EnergyPlus air properties can shift the native results. Electrical demand is still estimated with the configured COPs.

The native adapter checks completion, absence of severe errors, surface areas, all 48 weather hours, units, plug load and each zone's hourly mean temperature against the thermostat range with 0.25 K tolerance. It reads heating, cooling and equipment joules from SQLite. A missing executable, failed solve or missing values stop the study. A daily thermal difference larger than both 10% of the independent result and 0.5 kWh produces a warning.

## Audit files

- `envelope.csv` lists area, U and conductance for each exterior assembly.
- `zones.csv` maps solver names to architectural levels, net area, air volume and conductance.
- `hourly.csv` lists both days from hour 0 through 23, including the independent heating and cooling reference.
- `native-zones.csv` adds hourly zone air temperature and energy from EnergyPlus when requested.
- `plot.svg` shows both days on the same scale. `results.json` records assumptions, solver identification, totals, checks and any native differences.
