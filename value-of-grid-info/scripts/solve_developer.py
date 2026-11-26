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

import pypsa
import value_of_grid_info as lib


def system(truth, corridors=None) -> pypsa.Network:
    """The fixed 2030 system, with the grid as known from `corridors` (None: today's grid)."""
    n = lib.fix_capacities(pypsa.Network(truth))
    if corridors is None:
        return n
    known = lib.read_csv(corridors, index_col=0, dtype={"corridor": str}).known_share
    r = lib.clustered_pairs(n).map(known).fillna(1.0).clip(0, 1)
    # existing capacity (s_nom_min) scales with the known share; planned additions are kept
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
    lib.solve(n, solving, threads=threads, log=log)

    weight = n.snapshot_weightings.generators
    plant_avail = n.generators_t.p_max_pu[plant] * size  # MW per snapshot
    plant_MWh = float((plant_avail * weight).sum())
    vre = n.generators[n.generators.carrier.isin(lib.VRE)]
    # wind and solar per bus and snapshot: available and used
    available = (
        (n.generators_t.p_max_pu[vre.index] * vre.p_nom).T.groupby(vre.bus).sum().T
    )
    used = n.generators_t.p[vre.index].T.groupby(vre.bus).sum().T
    zones = lib.congestion_zones(n)
    in_zone = zones[available.columns].eq(zones[node], axis=0)
    zone_avail = (available * in_zone).sum(axis=1)
    rate = 1 - (used * in_zone).sum(axis=1) / zone_avail.where(zone_avail > 0)
    return dict(
        curtailment=float((plant_avail * rate.fillna(0) * weight).sum() / plant_MWh),
        avail_MWh=plant_MWh,
        shed_MWh=lib.shed_MWh(n),
    )


if __name__ == "__main__":
    sm = snakemake  # noqa: F821
    t0 = time.time()
    n = system(sm.input.truth, sm.input.get("corridors"))
    row = dict(
        grid=sm.wildcards.grid,
        node=sm.wildcards.node,
        **curtailment(
            n,
            sm.wildcards.node,
            sm.params.plant_MW,
            sm.params.solving,
            sm.threads,
            sm.log[0],
        ),
    )
    row["seconds"] = time.time() - t0
    with open(sm.output[0], "w") as f:
        json.dump(row, f, indent=1)
