# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Lift the OSM mask of one date from elec.nc lines to the corridors (pairs of
model nodes) of the model network: per corridor, the share of its existing
capacity that was known in OSM at that date.

elec.nc lines are mapped to model nodes through the busmaps of simplification
and clustering (elec -> elec_s -> elec_s_N). Lines that end up inside a single
model node do not appear in the model and are ignored.

Output (results/<run>/corridors/osm_<date>.csv), one row per corridor:
  s_existing_MVA  capacity of the corridor's elec.nc lines today
  s_known_MVA     the part of it a data user knew at that date
  known_share     s_known / s_existing (1 for corridors without existing lines)
"""

import pandas as pd
import pypsa
import value_of_grid_info as lib


def read_busmap(path) -> pd.Series:
    bm = pd.read_csv(path, index_col=0).squeeze("columns")

    def norm(v):
        if isinstance(v, float):
            return str(int(v)) if v == v else None
        return str(v)

    bm.index = bm.index.map(norm)
    return bm.map(norm)


def composite_busmap(busmap_s, busmap_c) -> pd.Series:
    """Map buses of elec.nc to model nodes (elec -> elec_s -> elec_s_N)."""
    return read_busmap(busmap_s).map(read_busmap(busmap_c))


def corridors(
    n_elec: pypsa.Network, busmap: pd.Series, s_known: pd.Series
) -> pd.DataFrame:
    L = n_elec.lines
    c0, c1 = L.bus0.map(busmap), L.bus1.map(busmap)
    between = c0.notna() & c1.notna() & (c0 != c1)
    pairs = pd.Series(
        [lib.pair(a, b) for a, b in zip(c0[between], c1[between])], L.index[between]
    )
    out = pd.DataFrame(
        {
            "s_existing_MVA": L.s_nom[between].groupby(pairs).sum(),
            "s_known_MVA": s_known.reindex(L.index)[between].groupby(pairs).sum(),
        }
    ).rename_axis("corridor")
    out["known_share"] = (out.s_known_MVA / out.s_existing_MVA).where(
        out.s_existing_MVA > 0, 1.0
    )
    return out


if __name__ == "__main__":
    sm = snakemake  # noqa: F821
    n_elec = pypsa.Network(sm.input.elec)
    mask = lib.read_csv(sm.input.mask, index_col=0, dtype={"Line": str})
    busmap = composite_busmap(sm.input.busmap_s, sm.input.busmap_c)
    corridors(n_elec, busmap, mask.s_known).to_csv(sm.output.corridors)
