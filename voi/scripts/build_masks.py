# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Measure, for every line of elec.nc, what OSM showed of it at past dates.

Input: OSM snapshots (voi/data/osm_history/<date>.json.gz: power lines with
tags and geometry as mapped on that date) and the hand-researched
commissioning dates of lines built since 2014 (voi/data/line_build_dates.csv).

Matching is geometric, because OSM way ids churn when ways are split or
redrawn. At date d a model line is

* missing from OSM, if < 50 % of its length lies within 500 m of ways that
  carry a usable voltage tag (>= 35 kV, as in clean_osm_data);
* otherwise known with a capacity scaled by the voltage and circuits tags of
  that time (along each stretch of the line the best-tagged matching way
  counts, so parallel lower-voltage ways do not dilute it).

Both are measured relative to the latest snapshot (the reference, "today"),
matched in the same way, so the reference reproduces the model grid exactly.

OSM history cannot tell an unmapped line from one that did not exist yet.
Lines that were built or changed after date d (line_build_dates.csv) are
therefore counted as correctly mapped, at today's capacity: each date then
measures data quality on the grid that existed at the time.

Output per date (results/<run>/masks/osm_<date>.csv), one row per elec.nc line:
  coverage       share of the line's length matched by usable OSM ways
  missing_osm    line not in OSM at that date
  not_built      new line not yet in service at that date
  changed_later  line built or upgraded after that date (any dated change)
  missing        missing_osm and not changed_later: unknown to a data user
  s_known        capacity a data user would assume [MVA]; 0 if missing
"""

import gzip
import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pypsa
import voi_lib as V
from shapely import wkt
from shapely.geometry import LineString

CRS = 32735  # UTM 35S
BUFFER = 500.0  # m
V_MIN = 35.0  # kV, osm.clean_osm_data.threshold_voltage in config.zm.tutorial.yaml


def first_number(x):
    try:
        return float(str(x).split(";")[0])
    except (TypeError, ValueError):
        return np.nan


def parse_circuits(tags):
    """Circuits as PyPSA-Earth reads them: circuits tag, else cables / 3, else 1."""
    c = first_number(tags.get("circuits"))
    if c == c:
        return c
    cab = first_number(tags.get("cables"))
    return max(cab / 3.0, 1.0) if cab == cab else 1.0


def load_snapshot(path) -> gpd.GeoDataFrame:
    els = [
        e
        for e in json.loads(gzip.decompress(open(path, "rb").read()))["elements"]
        if len(e.get("geometry", [])) > 1
    ]
    return gpd.GeoDataFrame(
        {
            "id": [e["id"] for e in els],
            "v": [first_number(e.get("tags", {}).get("voltage")) / 1e3 for e in els],
            "circ": [parse_circuits(e.get("tags", {})) for e in els],
        },
        geometry=[
            LineString([(p["lon"], p["lat"]) for p in e["geometry"]]) for e in els
        ],
        crs=4326,
    ).to_crs(CRS)


def model_lines(n_elec) -> gpd.GeoDataFrame:
    L = n_elec.lines
    return gpd.GeoDataFrame(
        {"v_nom": L.bus0.map(n_elec.buses.v_nom), "num_parallel": L.num_parallel},
        geometry=L.geometry.map(wkt.loads),
        crs=4326,
    ).to_crs(CRS)


def match_snapshot(lines: gpd.GeoDataFrame, hist: gpd.GeoDataFrame) -> pd.DataFrame:
    """Coverage and tag-based capacity scale of each model line by the ways of one snapshot.

    Ways are taken in order of decreasing (voltage x circuits) ratio to the
    model line, each contributing only the part of the line not yet covered.
    """
    usable = hist[hist.v >= V_MIN].copy()
    usable["geometry"] = usable.buffer(BUFFER)
    j = gpd.sjoin(
        lines[["geometry"]].rename_axis("line").reset_index(),
        usable[["v", "circ", "geometry"]],
        predicate="intersects",
    )
    out = []
    for li, grp in j.groupby("line"):
        g = lines.geometry[li]
        v_now, c_now = lines.v_nom[li], lines.num_parallel[li]
        ratio = np.minimum(grp.v.values / v_now, 1.0) * np.minimum(
            grp.circ.values / c_now, 1.0
        )
        done, acc = None, 0.0
        for k in np.argsort(-ratio):
            part = g.intersection(usable.geometry[grp.index_right.values[k]])
            new = part if done is None else part.difference(done)
            acc += ratio[k] * new.length
            done = part if done is None else done.union(part)
        cov = done.length / g.length if g.length else 0.0
        out.append((li, cov, acc / done.length if done.length else 0.0))
    df = pd.DataFrame(out, columns=["line", "coverage", "scale"]).set_index("line")
    return df.reindex(lines.index).fillna({"coverage": 0.0, "scale": 0.0})


def read_build_dates(path) -> pd.DataFrame:
    """Dated changes to the grid, one row per model line (undated rows are skipped)."""
    b = pd.read_csv(path, dtype={"lines": str})
    b = b[b.in_service.str.match(r"^\d{4}-\d{2}$")]
    return (
        b.assign(line=b.lines.str.split(";"))
        .explode("line")
        .assign(in_service=lambda x: pd.to_datetime(x.in_service))[
            ["line", "corridor", "role", "in_service"]
        ]
    )


def check_build_date_lines(n_elec: pypsa.Network, path):
    """
    line_build_dates.csv refers to elec.nc lines by id. Ids are only stable for
    the same OSM input (voi/data/osm_model_grid), so check that each id still
    is the line it was assigned to (endpoints within 2 km, length within 2 %).
    """
    ref = pd.read_csv(path, dtype={"line": str}).set_index("line")
    L, b = n_elec.lines, n_elec.buses
    bad = []
    for line, r in ref.iterrows():
        if line not in L.index:
            bad.append(f"{line}: not in elec.nc")
            continue
        ends = np.array(
            [
                [b.x[L.bus0[line]], b.y[L.bus0[line]]],
                [b.x[L.bus1[line]], b.y[L.bus1[line]]],
            ]
        )
        want = np.array([[r.x0, r.y0], [r.x1, r.y1]])
        km = 111.0 * min(np.abs(ends - want).max(), np.abs(ends[::-1] - want).max())
        if km > 2.0 or abs(L.length[line] / r.length_km - 1) > 0.02:
            bad.append(
                f"{line} ({r.corridor}): endpoints off by {km:.1f} km, length {L.length[line]:.0f} "
                f"vs {r.length_km:.0f} km"
            )
    if bad:
        raise ValueError(
            "line_build_dates.csv refers to elec.nc lines that have changed. Was the model built "
            "from a different OSM extract? Re-assign the line ids by hand (see voi/README.md).\n  "
            + "\n  ".join(bad)
        )


def build_masks(
    n_elec, snapshots: dict, build_dates: pd.DataFrame
) -> dict[str, pd.DataFrame]:
    lines = model_lines(n_elec)
    s_true = V.true_capacity(n_elec)
    ref_date = max(snapshots)
    ref = match_snapshot(lines, load_snapshot(snapshots[ref_date]))
    ref_present = ref.coverage >= 0.5
    out = {}
    for date, path in snapshots.items():
        m = match_snapshot(lines, load_snapshot(path))
        missing_osm = (m.coverage < 0.5) & ref_present
        scale = (m.scale / ref.scale).where(ref_present, 1.0).clip(upper=1.0)
        later = build_dates[build_dates.in_service > pd.Timestamp(date)]
        changed_later = lines.index.isin(later.line)
        not_built = lines.index.isin(later.line[later.role == "new line"])
        s_known = (
            (s_true * scale).where(~missing_osm, 0.0).where(~changed_later, s_true)
        )
        out[date] = pd.DataFrame(
            {
                "coverage": m.coverage,
                "missing_osm": missing_osm,
                "not_built": not_built,
                "changed_later": changed_later,
                "missing": missing_osm & ~changed_later,
                "s_known": s_known,
            }
        ).rename_axis("Line")
    return out


if __name__ == "__main__":
    sm = snakemake  # noqa: F821
    n_elec = pypsa.Network(sm.input.elec)
    check_build_date_lines(n_elec, sm.input.build_date_lines)
    dates = sm.params.dates
    masks = build_masks(
        n_elec,
        dict(zip(dates, sm.input.snapshots)),
        read_build_dates(sm.input.build_dates),
    )
    for date, out in zip(dates, sm.output.masks):
        masks[date].to_csv(out)
