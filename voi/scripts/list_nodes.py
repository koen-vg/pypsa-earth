# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Candidate sites for the developer case: every model node in Zambia with a solar profile."""

import pypsa
import voi_lib as V

if __name__ == "__main__":
    sm = snakemake  # noqa: F821
    nodes = V.candidate_nodes(pypsa.Network(sm.input.network))
    with open(sm.output[0], "w") as f:
        f.write("\n".join(nodes) + "\n")
