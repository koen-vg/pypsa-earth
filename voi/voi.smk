# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Value of grid data: rules plugged into the main workflow via `custom_rules` in
# voi/config.voi.yaml. Outputs go to results/<run>/ (masks, corridors, truth plan,
# developer runs); the figure data and figures go to voi/figure_data and voi/figures.
# See voi/README.md.

VOI = config["voi"]
VOI_RES = "results/" + RDIR
VOI_MODEL = "elec_s{simpl}_{clusters}_ec_l{ll}_{opts}".format(
    **{k: config["scenario"][k][0] for k in ["simpl", "clusters", "ll", "opts"]}
)
VOI_CLUSTERS = config["scenario"]["clusters"][0]
VOI_DATES = VOI["osm_dates"]
VOI_STUDY = VOI["study_dates"]
# OSM lines below this voltage are dropped by clean_osm_data, so they cannot count as mapped
VOI_V_MIN_KV = config["osm"]["clean_osm_data"]["threshold_voltage"] / 1e3
VOI_SOLVING = dict(
    name=config["solving"]["solver"]["name"],
    options=config["solving"]["solver_options"][config["solving"]["solver"]["options"]],
    load_shedding=config["solving"]["options"]["load_shedding"],
)


wildcard_constraints:
    grid=r"today|osm_\d{4}-\d{2}-\d{2}",
    date=r"\d{4}-\d{2}-\d{2}",
    node=r"[^/]+",


rule voi_osm_model_grid:
    # replaces download_osm_data: the model grid is a pinned OSM extract
    input:
        expand(
            "voi/data/osm_model_grid/{f}.gz",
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


rule voi_osm_history:
    # OSM power lines on a past date, from ohsome. The snapshots are shipped in
    # voi/data/osm_history, so this only runs for a date without one.
    params:
        bbox=VOI["osm_bbox"],
        v_min_kV=VOI_V_MIN_KV,
    output:
        "voi/data/osm_history/{date}.json.gz",
    script:
        "scripts/fetch_osm_history.py"


rule voi_masks:
    input:
        elec="networks/" + RDIR + "elec.nc",
        snapshots=expand("voi/data/osm_history/{date}.json.gz", date=VOI_DATES),
        build_dates="voi/data/line_build_dates.csv",
        substations="voi/data/substations.csv",
    params:
        dates=VOI_DATES,
        v_min_kV=VOI_V_MIN_KV,
    output:
        masks=expand(VOI_RES + "masks/osm_{date}.csv", date=VOI_DATES),
    resources:
        mem_mb=3000,
    script:
        "scripts/build_masks.py"


rule voi_corridors:
    input:
        mask=VOI_RES + "masks/osm_{date}.csv",
        elec="networks/" + RDIR + "elec.nc",
        busmap_s="resources/" + RDIR + "bus_regions/busmap_elec_s.csv",
        busmap_c="resources/" + RDIR + f"bus_regions/busmap_elec_s_{VOI_CLUSTERS}.csv",
    output:
        corridors=VOI_RES + "corridors/osm_{date}.csv",
    resources:
        mem_mb=3000,
    script:
        "scripts/build_corridors.py"


rule voi_truth:
    input:
        network="networks/" + RDIR + VOI_MODEL + ".nc",
    params:
        solving=VOI_SOLVING,
    output:
        network=VOI_RES + "truth.nc",
        summary=VOI_RES + "truth.json",
    log:
        solver="logs/" + RDIR + "voi_truth.log",
    threads: VOI["threads_truth"]
    resources:
        mem_mb=24000,
    script:
        "scripts/solve_truth.py"


checkpoint voi_nodes:
    input:
        network="networks/" + RDIR + VOI_MODEL + ".nc",
    output:
        VOI_RES + "developer/nodes.txt",
    script:
        "scripts/list_nodes.py"


def voi_corridors(w):
    # reality uses today's grid as is; a forecast uses the grid as known at its date
    if w.grid == "today":
        return {}
    return {"corridors": VOI_RES + "corridors/" + w.grid + ".csv"}


rule voi_developer:
    input:
        unpack(voi_corridors),
        truth=VOI_RES + "truth.nc",
    params:
        plant_MW=VOI["plant_MW"],
        solving=VOI_SOLVING,
    output:
        VOI_RES + "developer/{grid}/{node}.json",
    log:
        "logs/" + RDIR + "voi_developer/{grid}/{node}.log",
    threads: VOI["threads_developer"]
    resources:
        mem_mb=12000,
    script:
        "scripts/solve_developer.py"


def voi_developer_runs(w):
    nodes = open(checkpoints.voi_nodes.get().output[0]).read().split()
    grids = ["today"] + [f"osm_{d}" for d in VOI_STUDY]
    return expand(VOI_RES + "developer/{g}/{n}.json", g=grids, n=nodes)


rule voi_figure_data:
    input:
        runs=voi_developer_runs,
        masks=expand(VOI_RES + "masks/osm_{date}.csv", date=VOI_DATES),
        snapshots=expand("voi/data/osm_history/{date}.json.gz", date=VOI_DATES),
        elec="networks/" + RDIR + "elec.nc",
        regions="resources/"
        + RDIR
        + f"bus_regions/regions_onshore_elec_s_{VOI_CLUSTERS}.geojson",
        country_shapes="resources/" + RDIR + "shapes/country_shapes.geojson",
    params:
        osm_dates=VOI_DATES,
        study_dates=VOI_STUDY,
        v_min_kV=VOI_V_MIN_KV,
    output:
        runs=VOI_RES + "developer.csv",
        curtailment="voi/figure_data/developer_curtailment.csv",
        regret="voi/figure_data/developer_regret.csv",
        share="voi/figure_data/osm_grid_share.csv",
        osm_lines="voi/figure_data/osm_snapshot_lines.geojson",
        country="voi/figure_data/zambia.geojson",
        regions="voi/figure_data/model_regions.geojson",
        lines="voi/figure_data/model_lines.geojson",
    script:
        "scripts/export_figure_data.py"


rule voi_figures:
    input:
        rules.voi_figure_data.output,
    params:
        data="voi/figure_data",
        out="voi/figures",
    output:
        expand(
            "voi/figures/{fig}.{ext}",
            fig=["osm_maps", "developer_map", "developer_regret"],
            ext=["png", "svg"],
        ),
    script:
        "scripts/plot_figures.py"


rule voi_all:
    input:
        rules.voi_figures.output,
