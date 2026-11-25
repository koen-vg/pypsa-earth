# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Shared helpers for the value-of-grid-data study (see voi/README.md).

Two network levels are involved:

* ``elec.nc``: the unsimplified network, one line per OSM line with its native
  voltage and number of circuits. OSM data quality is measured on these lines
  (build_masks.py).
* the prepared model network (here 132 nodes): lines are corridors between
  model nodes. A corridor's capacity is scaled by the share of its underlying
  ``elec.nc`` capacity that was known at a given date.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

# PyPSA-Earth's scripts/ (for add_battery_constraints)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

VRE = ["solar", "onwind"]
EXT = {
    "Generator": "p_nom",
    "StorageUnit": "p_nom",
    "Store": "e_nom",
    "Link": "p_nom",
    "Line": "s_nom",
}


def read_csv(path, **kw) -> pd.DataFrame:
    """read_csv with exact float parsing (pandas' default parser can be off by one ulp)."""
    return pd.read_csv(path, float_precision="round_trip", **kw)


# ---------------------------------------------------------------------------
# Lines of elec.nc and model corridors
# ---------------------------------------------------------------------------


def read_busmap(path) -> pd.Series:
    bm = pd.read_csv(path, index_col=0).squeeze("columns")

    def norm(v):
        if isinstance(v, float):
            return str(int(v)) if v == v else None
        return str(v)

    bm.index = bm.index.map(norm)
    return bm.map(norm)


def composite_busmap(busmap_s, busmap_c) -> pd.Series:
    """Map buses of elec.nc to buses of the clustered network (elec -> elec_s -> elec_s_N)."""
    return read_busmap(busmap_s).map(read_busmap(busmap_c))


def line_capacity(lines, v_nom, num_parallel, n) -> pd.Series:
    """Thermal capacity [MVA] from line type, voltage and number of circuits."""
    i_nom = lines.type.map(n.line_types.i_nom)
    s = np.sqrt(3) * i_nom * v_nom * num_parallel
    return s.where(lines.type.astype(bool) & i_nom.notna(), lines.s_nom)


def true_capacity(n_elec: pypsa.Network) -> pd.Series:
    """Capacity [MVA] of each elec.nc line, as the model builds it from today's OSM tags."""
    L = n_elec.lines
    return line_capacity(L, L.bus0.map(n_elec.buses.v_nom), L.num_parallel, n_elec)


def source_lines(n_elec: pypsa.Network, busmap: pd.Series) -> pd.DataFrame:
    """elec.nc lines with the model corridor ("pair" of model nodes) they belong to."""
    lines = n_elec.lines.copy()
    lines["c0"] = lines.bus0.map(busmap)
    lines["c1"] = lines.bus1.map(busmap)
    lines = lines[lines[["c0", "c1"]].notna().all(axis=1)]
    lines["pair"] = ["|".join(sorted(p)) for p in zip(lines.c0, lines.c1)]
    lines["inter"] = lines.c0 != lines.c1
    lines["s_true"] = true_capacity(n_elec).reindex(lines.index)
    return lines


def corridor_capacity(lines: pd.DataFrame, s: pd.Series) -> pd.Series:
    """Sum of line capacity per corridor (lines inside one model node are ignored)."""
    m = lines.inter
    return s[m].groupby(lines.loc[m, "pair"]).sum()


def corridor_ratio(lines: pd.DataFrame, s_known: pd.Series) -> pd.Series:
    """Known / true existing capacity per corridor."""
    cap_true = corridor_capacity(lines, lines.s_true)
    cap_known = corridor_capacity(lines, s_known.reindex(lines.index)).reindex(
        cap_true.index, fill_value=0
    )
    return (cap_known / cap_true).where(cap_true > 0, 1.0)


def clustered_pairs(n: pypsa.Network) -> pd.Series:
    return pd.Series(
        ["|".join(sorted(p)) for p in zip(n.lines.bus0, n.lines.bus1)], n.lines.index
    )


# ---------------------------------------------------------------------------
# Candidate corridors for the 2030 plan
# ---------------------------------------------------------------------------


def delaunay_pairs(n: pypsa.Network) -> set[str]:
    from scipy.spatial import Delaunay

    b = n.buses[(n.buses.country == "ZM") & (n.buses.carrier == "AC")]
    tri = Delaunay(b[["x", "y"]].values)
    pairs = set()
    for simplex in tri.simplices:
        for i in range(3):
            a, c = b.index[simplex[i]], b.index[simplex[(i + 1) % 3]]
            pairs.add("|".join(sorted((a, c))))
    return pairs


def add_greenfield_candidates(n: pypsa.Network, detour: float = 1.25) -> pypsa.Network:
    """
    Let the planner build new corridors: an extendable zero-capacity line for
    every pair of Delaunay-neighbouring nodes without an existing line. Length
    is the great-circle distance x `detour`; cost per km and line type are the
    median / most common of the existing lines.
    """
    existing = set(clustered_pairs(n))
    ref = n.lines[n.lines.length > 0]
    cost_per_km = (ref.capital_cost / ref.length).median()
    typ = ref.type.mode().iloc[0]
    b = n.buses
    for pair in sorted(delaunay_pairs(n) - existing):
        a, c = pair.split("|")
        dx = np.radians(b.x[c] - b.x[a]) * np.cos(np.radians((b.y[a] + b.y[c]) / 2))
        dy = np.radians(b.y[c] - b.y[a])
        length = 6371.0 * np.hypot(dx, dy) * detour
        n.add(
            "Line",
            f"cand {pair}",
            bus0=a,
            bus1=c,
            type=typ,
            num_parallel=1.0,
            length=length,
            s_nom=0.0,
            s_nom_min=0.0,
            s_nom_extendable=True,
            s_max_pu=ref.s_max_pu.iloc[0],
            capital_cost=cost_per_km * length,
            carrier="AC",
        )
    return n


# ---------------------------------------------------------------------------
# Solving
# ---------------------------------------------------------------------------


def add_load_shedding(n: pypsa.Network, voll: float):
    """Lost load at `voll` [EUR/MWh], sized per bus as in PyPSA-Earth's solve_network."""
    if "load shedding" in n.carriers.index:
        return
    from solve_network import get_load_shedding_capacity

    n.add("Carrier", "load shedding")
    n.madd(
        "Generator",
        n.buses.index,
        " load shedding",
        bus=n.buses.index,
        carrier="load shedding",
        marginal_cost=voll,
        p_nom=get_load_shedding_capacity(n, safety_margin=1.2),
    )


def _battery_constraints(n, snapshots):
    from solve_network import add_battery_constraints

    add_battery_constraints(n)


def solve(n: pypsa.Network, solving: dict, threads: int, log=None) -> pypsa.Network:
    """
    Solve with lost load and transport flows: lines are capacity-limited links
    (the Kirchhoff voltage law constraints are dropped), for planning and
    dispatch alike. `solving` holds the solver name, its options (the preset
    named in the config's solving.solver.options) and the load-shedding price
    [EUR/kWh], as passed by the rules in voi.smk.
    """
    add_load_shedding(n, voll=solving["load_shedding"] * 1e3)
    options = dict(solving["options"], threads=threads)
    if log:
        options.update(LogFile=str(log), LogToConsole=0)
    n.optimize.create_model()
    if "Kirchhoff-Voltage-Law" in n.model.constraints:
        n.model.remove_constraints("Kirchhoff-Voltage-Law")
    status, cond = n.optimize.solve_model(
        extra_functionality=_battery_constraints,
        solver_name=solving["name"],
        solver_options=options,
    )
    # linopy reports a sub-optimal termination (numerical trouble) as status "ok"
    if status != "ok" or cond != "optimal":
        raise RuntimeError(f"solve failed: {status} {cond}")
    return n


def fix_capacities(n: pypsa.Network) -> pypsa.Network:
    """Freeze all extendable assets at their optimal capacity."""
    n = n.copy()
    for c, a in EXT.items():
        df = n.df(c)
        ext = df.index[df[f"{a}_extendable"]]
        df.loc[ext, a] = df.loc[ext, f"{a}_opt"]
        df.loc[ext, f"{a}_extendable"] = False
    return n


def shed_MWh(n: pypsa.Network) -> float:
    ls = n.generators.index[n.generators.carrier == "load shedding"]
    return float(
        n.generators_t.p[ls]
        .multiply(n.snapshot_weightings.generators, axis=0)
        .sum()
        .sum()
    )


def congestion_zones(n: pypsa.Network, tol=1.0) -> pd.DataFrame:
    """Per snapshot, the connected component of each bus in the graph of non-congested branches."""
    buses = n.buses.index
    idx = pd.Series(np.arange(len(buses)), buses)
    l, k = n.lines, n.links[n.links.carrier == "AC"]
    b0 = np.r_[idx[l.bus0].values, idx[k.bus0].values]
    b1 = np.r_[idx[l.bus1].values, idx[k.bus1].values]
    cap = np.r_[(l.s_nom * l.s_max_pu).values, (k.p_nom * k.p_max_pu).values]
    flow = np.c_[n.lines_t.p0[l.index].abs().values, n.links_t.p0[k.index].abs().values]
    lab = np.empty((len(n.snapshots), len(buses)), dtype=int)
    for t in range(len(n.snapshots)):
        open_ = (cap > 1e-3) & (flow[t] < cap - tol)
        g = coo_matrix(
            (np.ones(open_.sum()), (b0[open_], b1[open_])), shape=(len(buses),) * 2
        )
        lab[t] = connected_components(g, directed=False)[1]
    return pd.DataFrame(lab, n.snapshots, buses)


def candidate_nodes(n: pypsa.Network) -> list[str]:
    """Model nodes in Zambia that can host a solar plant."""
    return [
        b
        for b in n.buses.index
        if n.buses.at[b, "country"] == "ZM"
        and n.buses.at[b, "carrier"] == "AC"
        and f"{b} solar" in n.generators.index
    ]
