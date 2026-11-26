<!--
SPDX-FileCopyrightText: Open Energy Transition gGmbH
SPDX-License-Identifier: CC-BY-4.0
-->

# The value of improving grid data: reproduction package

Code and data behind the three figures of the blog post *The value of improving grid
data* (Open Energy Transition, 2026), which asks how much better OpenStreetMap (OSM) grid
data, the kind of data [MapYourGrid](https://mapyourgrid.org/) improves, is worth to a solar
PV developer in Zambia.

| Figure | What it shows |
|---|---|
| [`osm_maps`](figures/osm_maps.png) | Zambia's transmission grid in OSM from 2014 to July 2026, and the share of today's grid that was mapped at each date |
| [`developer_map`](figures/developer_map.png) | Curtailment of a new 200 MW solar plant at each of 132 sites: forecast with the OSM grid of 2018–2024, compared with reality (today's grid) |
| [`developer_regret`](figures/developer_regret.png) | What the forecast error costs a developer making a go / no-go decision, as a function of the break-even curtailment |

There are three ways to use this package, from seconds to hundreds of CPU hours:

1. **Look at the numbers**: [`figure_data/`](figure_data) has everything the figures show,
   as small CSV and GeoJSON files (described [below](#figure-data)).
2. **Redraw the figures** from `figure_data/` alone (seconds; needs only pandas,
   geopandas and matplotlib):
   ```bash
   # writes value-of-grid-info/figures/*.png and *.svg
   pixi run python value-of-grid-info/scripts/plot_figures.py
   ```
3. **Rerun the whole study**, from the raw input data to the figures (see
   [Full reproduction](#full-reproduction)).

## Method

The model is [PyPSA-Zambia](../README.md) at substation resolution: 132 nodes (the
simplified network with radial lines kept, not clustered), 6-hourly resolution for the
weather year 2013, transport flows, and lost load at 100 000 €/MWh. The grid is the OSM
grid as of November 2026. The figures label this "Jul 2026", the date of the latest OSM
snapshot, which matches the model grid to within 1 % of line length.

1. **OSM history.** Snapshots of the OSM power lines (≥ 35 kV with a voltage tag, the
   ones PyPSA-Earth uses) on 1 January 2014, 2016, …, 2024 and on 1 July 2026 are matched
   *geometrically* to the lines of today's model grid (`elec.nc`). A line counts as
   missing at a date if less than half of its length lies within 500 m of a mapped way.
   Otherwise its capacity is scaled by the voltage and circuits tags of that time: along
   the line, sampled every 50 m, the best-tagged way nearby counts. OSM way ids change too
   often to match lines by id. The few model lines that the July 2026 snapshot does not
   show (the model grid is a slightly later extract) count as known at every date. Per
   date, the known capacity of the lines is then summed per corridor between model nodes.
   [`scripts/build_masks.py`](scripts/build_masks.py),
   [`scripts/build_corridors.py`](scripts/build_corridors.py)
2. **Build dates.** OSM history cannot tell an unmapped line from one that did not exist
   yet: Zambian lines carry no `start_date` or lifecycle tags. About a quarter of today's
   grid was built after January 2014. Its commissioning dates were researched by hand
   ([below](#line-build-dates)). A line built (or upgraded) after a snapshot date counts as
   correctly mapped at that date, so each snapshot measures data quality on the grid that
   existed then.
3. **The 2030 system.** A capacity expansion for 2030 on today's grid (IRP 2030 demand of
   ≈ 41 TWh; solar, wind, OCGT, batteries and transmission extendable; new corridors
   allowed between neighbouring nodes) gives the future system that forecast and reality
   share. [`scripts/solve_truth.py`](scripts/solve_truth.py)
4. **Developer case.** For each of the 132 nodes, a 200 MW solar plant is added to the
   fixed 2030 system and a year of dispatch is optimised, once with today's grid (reality)
   and once per study date (2018, 2020, 2022, 2024) with the grid as mapped in OSM then
   (forecast). The forecast removes the existing line capacity that was missing from OSM.
   Planned new lines stay, since a developer takes them from published plans.
   Curtailment is that of all wind and solar in the plant's congestion zone (nodes linked
   to it by uncongested lines), shared pro rata. Unlike the plant's own dispatch, this
   metric does not depend on which of several equally cheap solutions the solver picks
   (it varies by less than 1.5 pp between solver runs).
   [`scripts/solve_developer.py`](scripts/solve_developer.py)
5. **Regret.** A developer builds at a site if its forecast curtailment is at most the
   break-even curtailment *C*. With a fixed tariff, a wrong decision costs |*C* − true
   curtailment| as a share of the plant's potential revenue. The figure shows this cost
   averaged over all 132 sites, as a function of *C*.
   [`scripts/export_figure_data.py`](scripts/export_figure_data.py)

## Contents

```
value-of-grid-info/
├── README.md
├── config.yaml               model and study configuration (on top of the light-data setup)
├── rules.smk                 Snakemake rules, plugged into the main workflow (custom_rules)
├── scripts/
│   ├── value_of_grid_info.py shared helpers (corridors, solving, congestion zones)
│   ├── fetch_osm_history.py  downloads an OSM snapshot from ohsome (only for missing dates)
│   ├── build_masks.py        OSM snapshots + build dates -> what was known of each line
│   ├── build_corridors.py    the same per corridor between model nodes
│   ├── solve_truth.py        2030 capacity expansion on today's grid
│   ├── list_nodes.py         candidate sites
│   ├── solve_developer.py    one dispatch run: one site, one grid version
│   ├── export_figure_data.py collects the runs, writes figure_data/
│   └── plot_figures.py       figure_data/ -> figures/
├── data/
│   ├── osm_model_grid/       pinned OSM extract the model grid is built from
│   ├── osm_history/          pinned OSM snapshots, 2014 - Jul 2026
│   ├── line_build_dates.csv  hand-researched commissioning dates (manual)
│   └── substations.csv       the substations their routes run through (from OSM)
├── figure_data/              the results behind the figures (CSV, GeoJSON)
└── figures/                  the three figures (PNG, SVG)
```

## Figure data

All files are in [`figure_data/`](figure_data). Dates are snapshot dates (`2026-07-01` is
today's grid, the reference). Geometries are simplified to 0.005° (≈ 500 m).

| File | Columns |
|---|---|
| `osm_grid_share.csv` | `date`; share of today's model grid (line length) that was `mapped_pct` in OSM, `existed_not_mapped_pct`, `not_built_pct` (not built yet); `coverage_of_existing_pct` = mapped / (mapped + existed, not mapped) |
| `osm_snapshot_lines.geojson` | OSM lines per snapshot: `date`, `voltage_kV` |
| `zambia.geojson` | country outline |
| `developer_curtailment.csv` | `node`, `grid_date` (grid the forecast uses; `2026-07-01` = reality), `curtailment_pct` of the new 200 MW plant, `error_pp` = forecast − true curtailment |
| `developer_regret.csv` | `break_even_curtailment_pct` (*C*), `regret_pct_<date>`: go / no-go regret averaged over all sites, in % of a plant's potential annual revenue, for the forecast with the OSM grid of `<date>` |
| `model_regions.geojson` | the 132 model regions (`node`), coloured in `developer_map` |
| `model_lines.geojson` | lines of the model grid: `line`, `v_nom_kV`, `length_km`, `known_<date>` (false = existed at that date but was missing from OSM) |

## Full reproduction

### Requirements

* The PyPSA-Zambia environment (`pixi install` at the repository root) and its light-data
  inputs: the tutorial data bundles and the 2013 ERA5 cutout for Zambia (downloaded by the
  workflow, ≈ 1.5 GB).
* [Gurobi](https://www.gurobi.com) with a licence (free for academic use). The rules use
  the solver and preset set in `solving.solver` (`gurobi-default` from
  `configs/solving.default.yaml`); another solver works if you change it there, but the
  numbers will differ slightly (see the note on reproducibility below).

### Running

From the repository root:

```bash
snakemake -j 8 value_of_grid_info_all --configfile config.zm.tutorial.yaml \
    test/config.zm.dispatch.yaml value-of-grid-info/config.yaml
```

This builds the 132-node model with the main PyPSA-Zambia workflow (run name
`value-of-grid-info`, files in `networks/value-of-grid-info`, `resources/value-of-grid-info`),
then runs the rules in [`rules.smk`](rules.smk), all prefixed `value_of_grid_info_`:

| Rule | Output | Cost |
|---|---|---|
| `osm_model_grid` | the pinned OSM extract, in place of `download_osm_data` | seconds |
| `osm_history` | `resources/value-of-grid-info/osm_history/<date>.json.gz`, only for dates without a shipped snapshot | a minute |
| main workflow, up to `prepare_network` | `networks/value-of-grid-info/elec_s_132_ec_lcopt_6h.nc` | minutes plus downloads, ≈ 6 GB |
| `masks` | `results/value-of-grid-info/masks/osm_<date>.csv` | ≈ 1 min |
| `corridors` | `results/value-of-grid-info/corridors/osm_<date>.csv` | seconds |
| `truth` | `results/value-of-grid-info/truth.nc`: the 2030 plan | one LP (≈ 4.9 M rows, 2.3 M columns): ≈ 15–20 min on 8 threads, ≈ 8 GB |
| `developer` (660 jobs) | `results/value-of-grid-info/developer/<grid>/<node>.json` | each ≈ 2–6 min on 4 threads, ≈ 6 GB |
| `figure_data`, `figures` | `value-of-grid-info/figure_data/`, `value-of-grid-info/figures/` | ≈ 1 min |

The developer runs dominate: 132 sites × 5 grid versions = 660 independent dispatch
problems, in total roughly 30 job-hours (≈ 120 core-hours). They are meant to run in
parallel, for example on a cluster through a Snakemake profile; `threads` and
`resources: mem_mb` are set on each rule. A run can also be split up:
`results/value-of-grid-info/developer/osm_2018-01-01/<node>.json` builds a single run, and
Snakemake skips runs that are already done.

To redo only the figure data and figures from finished runs, ask for
`value_of_grid_info_all` again; to check the OSM masks without solving anything, ask for
`results/value-of-grid-info/masks/osm_2018-01-01.csv`.

### Pinned inputs

Two inputs are shipped instead of downloaded, because a fresh download would differ:

* **The model grid** ([`data/osm_model_grid`](data/osm_model_grid)): the output of
  PyPSA-Earth's `download_osm_data` for Zambia, from Geofabrik's `zambia-latest.osm.pbf`
  as downloaded on 3 November 2026 (md5 `fdf6c58165cdd5773622e2cd1c8ba6aa`).
  `config.yaml` disables `download_osm_data`, and the rule
  `value_of_grid_info_osm_model_grid` unpacks this extract instead.
* **The OSM snapshots** ([`data/osm_history`](data/osm_history)): from the
  [ohsome API](https://api.ohsome.org) (HeiGIT's full-history OSM database), downloaded
  on 4 November 2026. Only the ways the method uses are kept: power lines and cables with a
  voltage of at least 35 kV, with their power, voltage, circuits and cables tags. OSM
  history is fixed, but a later download can still differ slightly, e.g. where data were
  redacted.

  The rule `value_of_grid_info_osm_history`
  ([`scripts/fetch_osm_history.py`](scripts/fetch_osm_history.py)) downloads a snapshot
  for a date that has none, to `resources/value-of-grid-info/osm_history/`; copy it to
  `data/osm_history` to pin it. To add a date, add it to `value-of-grid-info: osm_dates` in
  `config.yaml` (and to `study_dates` to forecast with it). The last of `osm_dates` is the
  reference ("today"); it should show the same grid as the model grid extract above.
  The shipped snapshots came from the same ohsome data, downloaded in 2-degree tiles with
  geometries clipped at tile borders; the fragments of each way are merged.

### Line build dates

[`data/line_build_dates.csv`](data/line_build_dates.csv) is the one piece of manual work.
It lists the major lines built or upgraded since 2014. Each row has the line's `route`,
its voltage today (`kv`), the route's length in the model grid (`length_km`), the date in
service (`YYYY-MM`), our confidence in that date, the kind of change (`role`), notes and a
source. Sources are ZESCO's integrated reports (2015–2017, 2022), lender and press
reports.

A route names the substations a line runs through, as in `Pensulo > Mpika > Kasama`;
`;` separates the legs of a branched route. The substations are in
[`data/substations.csv`](data/substations.csv), under the names the sources use, with their
OSM name (`osm_name`) and position. `build_masks.py` places each substation on the nearest
`elec.nc` bus of the route's voltage (within 3 km), follows the shortest path at that
voltage between consecutive substations, and dates every line along it, parallel lines
included. If a route's length differs from `length_km` by more than 5 % (a wrong path, or a
substation that ended up on another bus), or a substation has no bus nearby, the rule
`value_of_grid_info_masks` stops with an error. Routes do not depend on line or bus ids, so
they carry over to a newer OSM extract as long as the substations and lines are still
there.

How the dates are used (`build_masks.py`):

* A line whose row has a date after the snapshot date is treated as correctly mapped at
  that date, at today's capacity. This applies to all dated rows: new lines, the
  220 → 330 kV upgrade of Kafue – Muzuma – Victoria Falls (2017), and the second
  Kabwe – Pensulo circuit (2024).
* The "not built yet" share in `osm_maps` counts only `role = new line`.
* Rows without a `YYYY-MM` date (`pre-2014`) are documentation only (their routes are
  still checked).
* Undated lines (all 66/88 kV lines and smaller 132 kV lines) are assumed to have existed
  before 2014.

Caveats: the date of Pensulo – Msoro – Chipata West is uncertain (sources conflict between
2015 and 2016), and the completion of Leopards Hill – Rufunsa – Luangwa is assumed to be
the end of 2019. The second Kabwe – Pensulo circuit is never visible as missing, because
both model lines match the single older way.

### Reproducibility

Rebuilding the model with this configuration reproduces, attribute for attribute, the
network the published results were computed with. Every solve must end with an optimal
termination (`value_of_grid_info.solve` raises otherwise; note that linopy reports Gurobi's
*sub-optimal* termination as status `ok`). The solves are barrier runs without crossover,
so results depend slightly on hardware and thread count: rerunning a developer case on
another machine moves a site's curtailment by up to about 0.2 percentage points (15 sample
cases rerun with 8 instead of 4 threads on different hardware). That is for a fixed 2030
plan. The plan itself is close to degenerate (quite different line build-outs cost nearly
the same), so re-solving it elsewhere can shift individual sites by several percentage
points, while the averages shown in the figures move far less.

## Caveats

* One country, one weather year (2013), 6-hourly resolution, transport flows (no
  Kirchhoff voltage law), one 2030 scenario.
* The model cannot place a plant within a region: it uses the region's average solar
  profile, so a site's curtailment applies to the whole region in `developer_map`.
* Outdated grids cut some load pockets off; the forecast then shows load shedding there,
  which absorbs the plant's output and gives a too-optimistic forecast (blue in
  `developer_map`). A developer would likely recognise prices near the value of lost load
  as a data problem.
* July 2026 OSM is taken as the truth. Lines still missing from OSM today are missing from
  the model too.

## Licences

Code: AGPL-3.0-or-later. Text and figures: CC-BY-4.0. Data in `data/osm_model_grid`,
`data/osm_history` and the geometries in `figure_data/` are derived from OpenStreetMap,
© OpenStreetMap contributors, available under the
[Open Database License](https://opendatacommons.org/licenses/odbl/1-0/).
