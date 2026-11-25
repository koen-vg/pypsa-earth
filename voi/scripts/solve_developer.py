# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Developer case: curtailment of a new solar plant at one model node, dispatched
in the 2030 system (truth plan) with either today's grid ("today", reality) or
the grid as mapped in OSM at a past date ("osm_<date>", the forecast).

Only the grid data differ: the forecast removes the share of each corridor's
*existing* capacity that was missing from OSM at that date. Planned additions
stay, as a developer takes them from published plans.

Curtailment metric: wind and solar curtailment in the plant's congestion zone
(nodes linked to it by lines below their limit), shared pro rata by available
energy and applied to the plant's availability at each snapshot. Which of
several zero-cost generators the solver curtails is arbitrary; the zone's total
is not, so this metric is stable across solver runs (within ~1.5 pp).
"""

import json
import time

import numpy as np
import pandas as pd
import pypsa
import voi_lib as V


def system(truth, grid: str, mask=None, lines=None) -> pypsa.Network:
    n = V.fix_capacities(pypsa.Network(truth))
    if grid == "today":
        return n
    s_known = V.read_csv(mask, index_col=0, dtype={"Line": str}).s_known
    r = (
        V.clustered_pairs(n)
        .map(V.corridor_ratio(lines, s_known))
        .fillna(1.0)
        .clip(0, 1)
    )
    # existing capacity scales with the known share; planned additions are kept
    n.lines["s_nom"] = (n.lines.s_nom - n.lines.s_nom_min * (1 - r)).clip(lower=0.0)
    return n


def curtailment(
    n: pypsa.Network, node: str, size: float, solving: dict, threads: int, log=None
) -> dict:
    ref = f"{node} solar"
    plant = f"{node} dev solar"
    n.add(
        "Generator",
        plant,
        bus=node,
        carrier="solar",
        p_nom=size,
        marginal_cost=n.generators.at[ref, "marginal_cost"],
    )
    n.generators_t.p_max_pu[plant] = n.generators_t.p_max_pu[ref]
    V.solve(n, solving, threads=threads, log=log)

    w = n.snapshot_weightings.generators
    avail = n.generators_t.p_max_pu[plant] * size
    e = float((avail * w).sum())
    g = n.generators[n.generators.carrier.isin(V.VRE)]
    A = (
        (n.generators_t.p_max_pu[g.index] * g.p_nom).T.groupby(g.bus).sum().T
    )  # available
    U = n.generators_t.p[g.index].T.groupby(g.bus).sum().T  # used
    lab = V.congestion_zones(n)
    zone = lab[A.columns].eq(lab[node], axis=0)
    rate = 1 - (U * zone).sum(axis=1) / (A * zone).sum(axis=1).where(lambda x: x > 0)
    return dict(
        curtailment=float((avail * rate.fillna(0) * w).sum() / e),
        avail_MWh=e,
        shed_MWh=V.shed_MWh(n),
    )


if __name__ == "__main__":
    sm = snakemake  # noqa: F821
    grid, node = sm.wildcards.grid, sm.wildcards.node
    lines = None
    if grid != "today":
        n_elec = pypsa.Network(sm.input.elec)
        lines = V.source_lines(
            n_elec, V.composite_busmap(sm.input.busmap_s, sm.input.busmap_c)
        )
    t0 = time.time()
    n = system(sm.input.truth, grid, sm.input.get("mask"), lines)
    row = dict(
        grid=grid,
        node=node,
        **curtailment(
            n, node, sm.params.plant_MW, sm.params.solving, sm.threads, sm.log[0]
        ),
    )
    row["seconds"] = time.time() - t0
    with open(sm.output[0], "w") as f:
        json.dump(row, f, indent=1)
