# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
The 2030 system both the developer's forecast and reality share: capacity
expansion (generation, storage, transmission) on today's grid.

Besides reinforcing existing corridors, the planner may build new ones between
neighbouring model nodes (value_of_grid_info.add_greenfield_candidates).
"""

import json
import time

import pypsa
import value_of_grid_info as lib

if __name__ == "__main__":
    sm = snakemake  # noqa: F821
    n = pypsa.Network(sm.input.network)
    lib.add_greenfield_candidates(n)
    t0 = time.time()
    lib.solve(n, sm.params.solving, threads=sm.threads, log=sm.log.solver)
    n.export_to_netcdf(sm.output.network)
    w = n.snapshot_weightings.objective
    summary = dict(
        objective_EUR=float(n.objective),
        shed_MWh=lib.shed_MWh(n),
        load_MWh=float(n.loads_t.p_set.multiply(w, axis=0).sum().sum()),
        seconds=time.time() - t0,
    )
    for c, a in lib.EXT.items():
        df = n.df(c)[n.df(c)[f"{a}_extendable"]]
        new = (df[f"{a}_opt"] - df[f"{a}_min"]).clip(lower=0)
        for k, v in new.groupby(df.carrier).sum().items():
            summary[f"new_{c}_{k}"] = float(v)
    with open(sm.output.summary, "w") as f:
        json.dump(summary, f, indent=1)
