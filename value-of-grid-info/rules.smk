# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Value of grid information: rules plugged into the main workflow via `custom_rules`
# in value-of-grid-info/config.yaml. Outputs go to results/<run>/ (masks, corridors,
# truth plan, developer runs); the figure data and figures go to
# value-of-grid-info/figure_data and value-of-grid-info/figures. See
# value-of-grid-info/README.md.

VALUE_OF_GRID_INFO = config["value-of-grid-info"]
VALUE_OF_GRID_INFO_RESULTS = "results/" + RDIR
VALUE_OF_GRID_INFO_MODEL = "elec_s{simpl}_{clusters}_ec_l{ll}_{opts}".format(
    **{k: config["scenario"][k][0] for k in ["simpl", "clusters", "ll", "opts"]}
)
VALUE_OF_GRID_INFO_CLUSTERS = config["scenario"]["clusters"][0]
VALUE_OF_GRID_INFO_OSM_DATES = VALUE_OF_GRID_INFO["osm_dates"]
VALUE_OF_GRID_INFO_STUDY_DATES = VALUE_OF_GRID_INFO["study_dates"]
# OSM lines below this voltage are dropped by clean_osm_data, so they cannot count as mapped
VALUE_OF_GRID_INFO_V_MIN_KV = config["osm"]["clean_osm_data"]["threshold_voltage"] / 1e3
VALUE_OF_GRID_INFO_SOLVING = dict(
    name=config["solving"]["solver"]["name"],
    options=config["solving"]["solver_options"][config["solving"]["solver"]["options"]],
    load_shedding=config["solving"]["options"]["load_shedding"],
)


wildcard_constraints:
    grid=r"today|osm_\d{4}-\d{2}-\d{2}",
    date=r"\d{4}-\d{2}-\d{2}",
    node=r"[^/]+",


rule value_of_grid_info_osm_model_grid:
    # replaces download_osm_data: the model grid is a pinned OSM extract
    input:
        expand(
            "value-of-grid-info/data/osm_model_grid/{f}.gz",
            f=[
                "all_raw_cables.geojson",
                "all_raw_generators.geojson",
                "all_raw_generators.csv",
                "all_raw_lines.geojson",
                "all_raw_substations.geojson",
            ],
        ),
    output:
        cables="resources/" + RDIR + "osm/raw/all_raw_cables.geojson",
        generators="resources/" + RDIR + "osm/raw/all_raw_generators.geojson",
        generators_csv="resources/" + RDIR + "osm/raw/all_raw_generators.csv",
        lines="resources/" + RDIR + "osm/raw/all_raw_lines.geojson",
        substations="resources/" + RDIR + "osm/raw/all_raw_substations.geojson",
    run:
        import gzip, shutil

        for src, dst in zip(input, output):
            with gzip.open(src, "rb") as f, open(dst, "wb") as g:
                shutil.copyfileobj(f, g)


# OSM snapshots: the shipped one for a date (value-of-grid-info/data/osm_history), else
# a download. Shipped snapshots are plain inputs, never outputs of a rule, so Snakemake
# can never replace them.
def value_of_grid_info_snapshot(date):
    shipped = f"value-of-grid-info/data/osm_history/{date}.json.gz"
    if os.path.exists(shipped):
        return shipped
    return f"resources/{RDIR}osm_history/{date}.json.gz"


VALUE_OF_GRID_INFO_SNAPSHOTS = [
    value_of_grid_info_snapshot(date) for date in VALUE_OF_GRID_INFO_OSM_DATES
]


rule value_of_grid_info_osm_history:
    # OSM power lines on a past date, from ohsome, for a date without a shipped snapshot
    params:
        bbox=VALUE_OF_GRID_INFO["osm_bbox"],
        v_min_kV=VALUE_OF_GRID_INFO_V_MIN_KV,
    output:
        "resources/" + RDIR + "osm_history/{date}.json.gz",
    script:
        "scripts/fetch_osm_history.py"


rule value_of_grid_info_masks:
    input:
        elec="networks/" + RDIR + "elec.nc",
        snapshots=VALUE_OF_GRID_INFO_SNAPSHOTS,
        build_dates="value-of-grid-info/data/line_build_dates.csv",
        substations="value-of-grid-info/data/substations.csv",
    params:
        dates=VALUE_OF_GRID_INFO_OSM_DATES,
        v_min_kV=VALUE_OF_GRID_INFO_V_MIN_KV,
    output:
        masks=expand(
            VALUE_OF_GRID_INFO_RESULTS + "masks/osm_{date}.csv",
            date=VALUE_OF_GRID_INFO_OSM_DATES,
        ),
    resources:
        mem_mb=3000,
    script:
        "scripts/build_masks.py"


rule value_of_grid_info_corridors:
    input:
        mask=VALUE_OF_GRID_INFO_RESULTS + "masks/osm_{date}.csv",
        elec="networks/" + RDIR + "elec.nc",
        busmap_s="resources/" + RDIR + "bus_regions/busmap_elec_s.csv",
        busmap_c="resources/"
        + RDIR
        + f"bus_regions/busmap_elec_s_{VALUE_OF_GRID_INFO_CLUSTERS}.csv",
    output:
        corridors=VALUE_OF_GRID_INFO_RESULTS + "corridors/osm_{date}.csv",
    resources:
        mem_mb=3000,
    script:
        "scripts/build_corridors.py"


rule value_of_grid_info_truth:
    input:
        network="networks/" + RDIR + VALUE_OF_GRID_INFO_MODEL + ".nc",
    params:
        solving=VALUE_OF_GRID_INFO_SOLVING,
    output:
        network=VALUE_OF_GRID_INFO_RESULTS + "truth.nc",
        summary=VALUE_OF_GRID_INFO_RESULTS + "truth.json",
    log:
        solver="logs/" + RDIR + "truth.log",
    threads: VALUE_OF_GRID_INFO["threads_truth"]
    resources:
        mem_mb=24000,
    script:
        "scripts/solve_truth.py"


checkpoint value_of_grid_info_nodes:
    input:
        network="networks/" + RDIR + VALUE_OF_GRID_INFO_MODEL + ".nc",
    output:
        VALUE_OF_GRID_INFO_RESULTS + "developer/nodes.txt",
    script:
        "scripts/list_nodes.py"


def value_of_grid_info_corridor_input(w):
    # reality uses today's grid as is; a forecast uses the grid as known at its date
    if w.grid == "today":
        return {}
    return {"corridors": VALUE_OF_GRID_INFO_RESULTS + "corridors/" + w.grid + ".csv"}


rule value_of_grid_info_developer:
    input:
        unpack(value_of_grid_info_corridor_input),
        truth=VALUE_OF_GRID_INFO_RESULTS + "truth.nc",
    params:
        plant_MW=VALUE_OF_GRID_INFO["plant_MW"],
        solving=VALUE_OF_GRID_INFO_SOLVING,
    output:
        VALUE_OF_GRID_INFO_RESULTS + "developer/{grid}/{node}.json",
    log:
        "logs/" + RDIR + "developer/{grid}/{node}.log",
    threads: VALUE_OF_GRID_INFO["threads_developer"]
    resources:
        mem_mb=12000,
    script:
        "scripts/solve_developer.py"


def value_of_grid_info_developer_runs(w):
    nodes = open(checkpoints.value_of_grid_info_nodes.get().output[0]).read().split()
    grids = ["today"] + [f"osm_{d}" for d in VALUE_OF_GRID_INFO_STUDY_DATES]
    return expand(
        VALUE_OF_GRID_INFO_RESULTS + "developer/{g}/{n}.json", g=grids, n=nodes
    )


rule value_of_grid_info_figure_data:
    input:
        runs=value_of_grid_info_developer_runs,
        masks=expand(
            VALUE_OF_GRID_INFO_RESULTS + "masks/osm_{date}.csv",
            date=VALUE_OF_GRID_INFO_OSM_DATES,
        ),
        snapshots=VALUE_OF_GRID_INFO_SNAPSHOTS,
        elec="networks/" + RDIR + "elec.nc",
        regions="resources/"
        + RDIR
        + f"bus_regions/regions_onshore_elec_s_{VALUE_OF_GRID_INFO_CLUSTERS}.geojson",
        country_shapes="resources/" + RDIR + "shapes/country_shapes.geojson",
    params:
        osm_dates=VALUE_OF_GRID_INFO_OSM_DATES,
        study_dates=VALUE_OF_GRID_INFO_STUDY_DATES,
        v_min_kV=VALUE_OF_GRID_INFO_V_MIN_KV,
    output:
        runs=VALUE_OF_GRID_INFO_RESULTS + "developer.csv",
        curtailment="value-of-grid-info/figure_data/developer_curtailment.csv",
        regret="value-of-grid-info/figure_data/developer_regret.csv",
        share="value-of-grid-info/figure_data/osm_grid_share.csv",
        osm_lines="value-of-grid-info/figure_data/osm_snapshot_lines.geojson",
        country="value-of-grid-info/figure_data/zambia.geojson",
        regions="value-of-grid-info/figure_data/model_regions.geojson",
        lines="value-of-grid-info/figure_data/model_lines.geojson",
    script:
        "scripts/export_figure_data.py"


rule value_of_grid_info_figures:
    input:
        rules.value_of_grid_info_figure_data.output,
    params:
        data="value-of-grid-info/figure_data",
        out="value-of-grid-info/figures",
    output:
        expand(
            "value-of-grid-info/figures/{fig}.{ext}",
            fig=["osm_maps", "developer_map", "developer_regret"],
            ext=["png", "svg"],
        ),
    script:
        "scripts/plot_figures.py"


rule value_of_grid_info_all:
    input:
        rules.value_of_grid_info_figures.output,
