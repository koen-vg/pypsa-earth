# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Collect the developer runs and write everything the three figures show to
value-of-grid-info/figure_data/ (small CSV and GeoJSON files, described in
value-of-grid-info/README.md).
Geometries are simplified to 0.005 degrees (~500 m), invisible at figure size.
"""

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pypsa
import value_of_grid_info as lib

SIMPLIFY = 0.005  # degrees
BREAK_EVEN = np.round(np.arange(0.0, 0.4001, 0.0005), 4)  # break-even curtailment C


def collect(paths) -> pd.DataFrame:
    d = pd.DataFrame([json.loads(Path(p).read_text()) for p in paths])
    return d.sort_values(["grid", "node"], key=lambda s: s.map(str)).reset_index(
        drop=True
    )


# ---------------------------------------------------------------------------
# Developer case
# ---------------------------------------------------------------------------


def curtailment_table(c: pd.DataFrame, study: list, today: str) -> pd.DataFrame:
    """Long table: forecast curtailment per site and grid date, and its error."""
    true = c["today"]
    rows = [
        pd.DataFrame(
            {
                "node": c.index,
                "grid_date": d,
                "curtailment_pct": 100 * c[f"osm_{d}"],
                "error_pp": 100 * (c[f"osm_{d}"] - true),
            }
        )
        for d in study
    ]
    rows.append(
        pd.DataFrame(
            {
                "node": c.index,
                "grid_date": today,
                "curtailment_pct": 100 * true,
                "error_pp": 0.0,
            }
        )
    )
    return pd.concat(rows)


def regret_curve(forecast: pd.Series, true: pd.Series, C: np.ndarray) -> np.ndarray:
    """
    Go / no-go regret, averaged over all candidate sites, at each break-even
    curtailment C [% of a plant's potential revenue]. A site is built if its
    forecast curtailment is at most C; a wrong decision costs |C - true curtailment|.
    """
    t = true.values[None]  # sites along axis 1, break-even values along axis 0
    f = forecast.reindex(true.index).values[None]
    C = C[:, None]
    wrong = (t <= C) != (f <= C)
    return 100 * (np.abs(C - t) * wrong).mean(1)


# ---------------------------------------------------------------------------
# Maps
# ---------------------------------------------------------------------------


def osm_snapshot_lines(snapshots: dict, zm, v_min_kV: float) -> gpd.GeoDataFrame:
    """The OSM lines the model can use (voltage tag >= v_min_kV), per snapshot."""
    frames = []
    for date, path in snapshots.items():
        w = lib.load_snapshot(path, v_min_kV)
        g = gpd.GeoDataFrame(
            {"date": date, "voltage_kV": w.v.values},
            geometry=w.geometry.values,
            crs=4326,
        ).clip(zm)
        g["geometry"] = g.simplify(SIMPLIFY)
        frames.append(g[~g.is_empty])
    return pd.concat(frames, ignore_index=True)


def grid_share(masks: dict, km: pd.Series) -> pd.DataFrame:
    """Today's model grid (line length = 100 %) at each date: mapped / existed, not mapped / not built."""
    rows = []
    for date, m in masks.items():
        miss = m.missing_osm.reindex(km.index).astype(bool)
        nb = m.not_built.reindex(km.index).astype(bool)
        rows.append(
            dict(
                date=date,
                mapped_pct=km[~miss].sum(),
                existed_not_mapped_pct=km[miss & ~nb].sum(),
                not_built_pct=km[miss & nb].sum(),
            )
        )
    s = pd.DataFrame(rows).set_index("date").div(km.sum()).mul(100)
    s["coverage_of_existing_pct"] = (
        100 * s.mapped_pct / (s.mapped_pct + s.existed_not_mapped_pct)
    )
    return s


def model_lines(n_elec: pypsa.Network, masks: dict, study: list) -> gpd.GeoDataFrame:
    """Lines of elec.nc, with whether a data user knew each one at each study date."""
    L = lib.elec_lines(n_elec)
    lines = gpd.GeoDataFrame(
        {
            "line": L.index,
            "v_nom_kV": L.v_nom.values,
            "length_km": L.length_km.round(2).values,
        },
        geometry=L.geometry.simplify(SIMPLIFY).values,
        crs=4326,
    )
    # existing but unmapped lines are unknown
    for d in study:
        lines[f"known_{d}"] = ~masks[d].missing.reindex(L.index).astype(bool).values
    return lines


if __name__ == "__main__":
    sm = snakemake  # noqa: F821
    out = {k: Path(v) for k, v in sm.output.items()}
    dates, study = list(sm.params.osm_dates), list(sm.params.study_dates)
    today = dates[-1]
    v_min_kV = sm.params.v_min_kV

    # developer case: true (today's grid) and forecast curtailment per site
    runs = collect(sm.input.runs)
    runs.to_csv(out["runs"], index=False)
    c = runs.pivot(index="node", columns="grid", values="curtailment")
    curtailment_table(c, study, today).to_csv(out["curtailment"], index=False)
    regret = pd.DataFrame(
        {d: regret_curve(c[f"osm_{d}"], c["today"], BREAK_EVEN) for d in study},
        index=pd.Index(100 * BREAK_EVEN, name="break_even_curtailment_pct"),
    )
    regret.add_prefix("regret_pct_").to_csv(out["regret"])

    # maps
    shapes = gpd.read_file(sm.input.country_shapes)
    zm = shapes.simplify(SIMPLIFY).to_frame("geometry").set_crs(4326)
    zm.to_file(out["country"], driver="GeoJSON")
    regions = gpd.read_file(sm.input.regions)[["name", "geometry"]].rename(
        columns={"name": "node"}
    )
    regions["node"] = regions.node.astype(str)
    regions["geometry"] = regions.simplify(SIMPLIFY)
    regions.to_file(out["regions"], driver="GeoJSON")

    masks = {
        d: lib.read_csv(p, index_col=0, dtype={"Line": str})
        for d, p in zip(dates, sm.input.masks)
    }
    n_elec = pypsa.Network(sm.input.elec)
    grid_share(masks, n_elec.lines.length).to_csv(out["share"], float_format="%.3f")
    osm_snapshot_lines(
        dict(zip(dates, sm.input.snapshots)), shapes.union_all(), v_min_kV
    ).to_file(out["osm_lines"], driver="GeoJSON")
    model_lines(n_elec, masks, study).to_file(out["lines"], driver="GeoJSON")
