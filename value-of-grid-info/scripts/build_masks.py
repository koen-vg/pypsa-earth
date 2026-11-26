# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Measure, for every line of elec.nc, what OSM showed of it at past dates.

Input: OSM snapshots (value-of-grid-info/data/osm_history/<date>.json.gz: power lines with
tags and geometry as mapped on that date) and the hand-researched
commissioning dates of lines built since 2014 (value-of-grid-info/data/line_build_dates.csv,
with routes through the substations in value-of-grid-info/data/substations.csv).

Matching is geometric, because OSM way ids churn when ways are split or
redrawn. At date d a model line is

* missing from OSM, if < 50 % of its length lies within 500 m of ways that
  carry a usable voltage tag (>= the threshold_voltage of clean_osm_data);
* otherwise known with a capacity scaled by the voltage and circuits tags of
  that time. Along the line (sampled every 50 m) the best-tagged way nearby
  counts, so parallel lower-voltage ways do not dilute it. Sampling makes the
  result independent of how OSM cuts a line into ways.

Both are measured relative to the latest snapshot (the reference, "today"),
matched in the same way, so the reference reproduces the model grid exactly.
The few model lines the reference does not show (the model grid is a slightly
later OSM extract) count as known, at full capacity, at every date.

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

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import pypsa
import shapely
import value_of_grid_info as lib

CRS = 32735  # UTM 35S
BUFFER = 500.0  # m
STEP = 50.0  # m, sampling of model lines
MAX_KM = 3.0  # a substation in substations.csv to its elec.nc bus


def match_snapshot(lines: gpd.GeoDataFrame, hist: gpd.GeoDataFrame) -> pd.DataFrame:
    """
    Coverage and tag-based capacity scale of each model line by the (usable) ways of one snapshot.

    The line is sampled every STEP m. A point is covered if a way lies within
    BUFFER; its ratio is that of the best-tagged such way, (voltage x circuits)
    relative to the model line, at most 1. coverage = share of covered points,
    scale = mean ratio over covered points.
    """
    tree = shapely.STRtree(hist.geometry.values)
    out = []
    for li, g in lines.geometry.items():
        pts = [
            line.interpolate(x)
            for line in getattr(g, "geoms", [g])
            for x in np.arange(STEP / 2, line.length, STEP)
        ]
        if not pts:
            out.append((li, 0.0, 0.0))
            continue
        pi, wi = tree.query(pts, predicate="dwithin", distance=BUFFER)
        ratio = np.minimum(hist.v.values[wi] / lines.v_nom[li], 1.0) * np.minimum(
            hist.circ.values[wi] / lines.num_parallel[li], 1.0
        )
        best = pd.Series(ratio).groupby(pi).max()
        out.append((li, len(best) / len(pts), best.mean() if len(best) else 0.0))
    return pd.DataFrame(out, columns=["line", "coverage", "scale"]).set_index("line")


def route_lines(n_elec: pypsa.Network, route: str, kv: float, substations) -> tuple:
    """
    elec.nc lines of a route such as "Pensulo > Mpika > Kasama" (";" separates
    branches), and the route's length [km].

    Each substation is placed on the nearest elec.nc bus of voltage `kv`
    (within MAX_KM). Each leg follows the shortest path at that voltage, and
    all parallel lines along the path belong to the route.
    """
    L, B = n_elec.lines, n_elec.buses
    at_v = L[L.bus0.map(B.v_nom) == kv]
    G = nx.Graph()
    for b0, b1, km in zip(at_v.bus0, at_v.bus1, at_v.length):
        if not G.has_edge(b0, b1) or G[b0][b1]["km"] > km:
            G.add_edge(b0, b1, km=km)
    buses = B.loc[list(G.nodes)]

    def bus(name):
        if name not in substations.index:
            raise ValueError(f"{name!r} is not in substations.csv")
        lon, lat = substations.loc[name, ["lon", "lat"]]
        km = 111.0 * np.hypot((buses.x - lon) * np.cos(np.radians(lat)), buses.y - lat)
        if km.min() > MAX_KM:
            raise ValueError(f"no {kv:.0f} kV bus within {MAX_KM} km of {name}")
        return km.idxmin()

    hops = set()
    for leg in route.split(";"):
        stops = [bus(x.strip()) for x in leg.split(">")]
        for u, v in zip(stops, stops[1:]):
            path = nx.shortest_path(G, u, v, weight="km")
            hops |= {frozenset(h) for h in zip(path, path[1:])}
    lines = at_v.index[[frozenset(h) in hops for h in zip(at_v.bus0, at_v.bus1)]]
    return list(lines), sum(G.edges[tuple(h)]["km"] for h in hops)


def read_build_dates(n_elec: pypsa.Network, path, substations_path) -> pd.DataFrame:
    """
    Dated changes to the grid (line_build_dates.csv), one row per elec.nc line.

    Each route is resolved to elec.nc lines (route_lines). Its length must be
    within 5 % of the recorded `length_km`, which catches a route that takes a
    wrong path or a substation that moved to another bus. Undated rows
    (pre-2014) are checked as well, but not returned.
    """
    substations = pd.read_csv(substations_path, index_col="name")
    b = pd.read_csv(path)
    rows, bad = [], []
    for r in b.itertuples():
        try:
            lines, km = route_lines(n_elec, r.route, r.kv, substations)
        except (ValueError, nx.NetworkXException) as e:
            bad.append(f"{r.route}: {e}")
            continue
        if abs(km / r.length_km - 1) > 0.05:
            bad.append(
                f"{r.route}: {km:.0f} km in elec.nc, {r.length_km:.0f} km recorded"
            )
        rows += [(line, r.route, r.role, r.in_service) for line in lines]
    if bad:
        raise ValueError(
            "line_build_dates.csv: routes do not resolve on this elec.nc "
            "(see value-of-grid-info/README.md)"
            "\n  " + "\n  ".join(bad)
        )
    out = pd.DataFrame(rows, columns=["line", "route", "role", "in_service"])
    out = out[out.in_service.str.match(r"^\d{4}-\d{2}$")]
    return out.assign(in_service=pd.to_datetime(out.in_service))


def build_masks(
    n_elec, snapshots: dict, build_dates: pd.DataFrame, v_min_kV: float
) -> dict[str, pd.DataFrame]:
    lines = lib.elec_lines(n_elec).to_crs(CRS)
    s_true = lines.s_nom

    def match(path):
        return match_snapshot(lines, lib.load_snapshot(path, v_min_kV).to_crs(CRS))

    ref = match(snapshots[max(snapshots)])
    ref_present = ref.coverage >= 0.5
    out = {}
    for date, path in snapshots.items():
        m = match(path)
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
    dates = sm.params.dates
    masks = build_masks(
        n_elec,
        dict(zip(dates, sm.input.snapshots)),
        read_build_dates(n_elec, sm.input.build_dates, sm.input.substations),
        sm.params.v_min_kV,
    )
    for date, out in zip(dates, sm.output.masks):
        masks[date].to_csv(out)
