# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Collect the developer runs and write everything the three figures show to
voi/figure_data/ (small CSV and GeoJSON files, described in voi/README.md).
Geometries are simplified to 0.005 degrees (~500 m), invisible at figure size.
"""

import gzip
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pypsa
import voi_lib as V
from shapely import wkt
from shapely.geometry import LineString

SIMPLIFY = 0.005  # degrees
BREAK_EVEN = np.round(np.arange(0.0, 0.4001, 0.0005), 4)  # break-even curtailment C


def collect(paths) -> pd.DataFrame:
    d = pd.DataFrame([json.loads(Path(p).read_text()) for p in paths])
    return d.sort_values(["grid", "node"], key=lambda s: s.map(str)).reset_index(
        drop=True
    )


def osm_snapshot_lines(snapshots: dict, zm) -> gpd.GeoDataFrame:
    """OSM lines >= 35 kV with a voltage tag (the ones the model can use) per snapshot."""
    frames = []
    for date, path in snapshots.items():
        rows = []
        for e in json.loads(gzip.decompress(open(path, "rb").read()))["elements"]:
            try:
                v = float(str(e.get("tags", {}).get("voltage")).split(";")[0]) / 1e3
            except ValueError:
                continue
            if v >= 35 and len(e.get("geometry", [])) > 1:
                rows.append(
                    (v, LineString([(p["lon"], p["lat"]) for p in e["geometry"]]))
                )
        g = gpd.GeoDataFrame(
            {"date": date, "voltage_kV": [r[0] for r in rows]},
            geometry=[r[1] for r in rows],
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


def regret_curve(fc: pd.Series, ct: pd.Series, c: np.ndarray) -> np.ndarray:
    """
    Go / no-go regret, averaged over all candidate sites, at each break-even
    curtailment C [% of a plant's potential revenue]. A site is built if its
    forecast curtailment is at most C; a wrong decision costs |C - true curtailment|.
    """
    a, b, h = ct.values[None], fc.reindex(ct.index).values[None], c[:, None]
    return 100 * (np.abs(h - a) * ((a <= h) != (b <= h))).mean(1)


if __name__ == "__main__":
    sm = snakemake  # noqa: F821
    out = {k: Path(v) for k, v in sm.output.items()}
    dates, study = list(sm.params.osm_dates), list(sm.params.study_dates)
    today = dates[-1]

    # developer case: true (today's grid) and forecast curtailment per site
    runs = collect(sm.input.runs)
    runs.to_csv(sm.output.runs, index=False)
    c = runs.pivot(index="node", columns="grid", values="curtailment")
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
    pd.concat(rows).to_csv(out["curtailment"], index=False)

    regret = pd.DataFrame(
        {d: regret_curve(c[f"osm_{d}"], true, BREAK_EVEN) for d in study},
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
        d: V.read_csv(p, index_col=0, dtype={"Line": str})
        for d, p in zip(dates, sm.input.masks)
    }
    n_elec = pypsa.Network(sm.input.elec)
    L = n_elec.lines
    grid_share(masks, L.length).to_csv(out["share"], float_format="%.3f")
    osm_snapshot_lines(
        dict(zip(dates, sm.input.snapshots)), shapes.union_all()
    ).to_file(out["osm_lines"], driver="GeoJSON")

    lines = gpd.GeoDataFrame(
        {
            "line": L.index,
            "v_nom_kV": L.bus0.map(n_elec.buses.v_nom).values,
            "length_km": L.length.round(2).values,
        },
        geometry=L.geometry.map(wkt.loads).values,
        crs=4326,
    )
    lines["geometry"] = lines.simplify(SIMPLIFY)
    for (
        d
    ) in (
        study
    ):  # lines a data user knew at each date (existing but unmapped lines are unknown)
        lines[f"known_{d}"] = ~masks[d].missing.reindex(L.index).astype(bool).values
    lines.to_file(out["lines"], driver="GeoJSON")
