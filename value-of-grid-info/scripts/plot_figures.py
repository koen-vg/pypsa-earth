# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Draw the three blog figures from value-of-grid-info/figure_data/ alone (no
model runs needed):

  osm_maps          how the OSM grid filled in, 2014 - Jul 2026
  developer_map     forecast and error of a 200 MW plant's curtailment per site
  developer_regret  go / no-go regret over the break-even curtailment

Standalone:
  python value-of-grid-info/scripts/plot_figures.py \
      [--data value-of-grid-info/figure_data] [--out value-of-grid-info/figures]
Each figure is written as PNG and as SVG (text as paths, coordinates rounded to 0.1 pt).
"""

import argparse
import re
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.colors as mcolors  # noqa: E402
import matplotlib.patheffects as pe  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

BLUE, ORANGE = "#2a78d6", "#eb6834"
INK, INK2, MUTED, GRID = "#0b0b0b", "#52514e", "#9a9893", "#e4e3df"
LINE = "#1d3557"  # transmission lines in all maps
LAND = "#ecebe8"
LW_HV, LW_LV = 1.6, 0.45
FS = 12  # base text: ticks, axis labels, panel titles
FS_NOTE = 11  # annotations and legends
plt.rcParams.update(
    {
        "font.size": FS,
        "axes.edgecolor": INK2,
        "axes.labelcolor": INK2,
        "xtick.color": INK2,
        "ytick.color": INK2,
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.6,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "lines.linewidth": 2,
        "legend.frameon": False,
        "figure.dpi": 110,
        "savefig.dpi": 200,
        "savefig.bbox": "tight",
        "axes.titlelocation": "left",
        "axes.titlesize": FS,
        "svg.fonttype": "path",
        "svg.hashsalt": "value-of-grid-info",
        "axes.titlecolor": INK,
    }
)


def label(d: str) -> str:
    return d[:4] if d.endswith("01-01") else pd.Timestamp(d).strftime("%b %Y")


def save(fig, out: Path, name: str):
    fig.savefig(out / f"{name}.png", metadata={"Software": None})
    fig.savefig(out / f"{name}.svg", metadata={"Date": None})
    svg = (out / f"{name}.svg").read_text()
    svg = re.sub(
        r' d="[^"]*"', lambda m: re.sub(r"(\d+\.\d)\d+", r"\1", m.group(0)), svg
    )
    (out / f"{name}.svg").write_text(svg)
    plt.close(fig)


# ---------------------------------------------------------------------------
# 1. How the OSM grid filled in
# ---------------------------------------------------------------------------


def osm_maps(data: Path, out: Path):
    share = pd.read_csv(data / "osm_grid_share.csv", index_col="date")
    dates = list(share.index)
    osm = gpd.read_file(data / "osm_snapshot_lines.geojson")
    zm = gpd.read_file(data / "zambia.geojson")
    future = dict(facecolor="white", edgecolor=MUTED, hatch="/////", lw=0)

    fig = plt.figure(figsize=(14, 2.15))
    gs = fig.add_gridspec(
        2, len(dates), height_ratios=[1, 0.11], hspace=0.1, wspace=0.06
    )
    pairs = []
    for j, d in enumerate(dates):
        ax = fig.add_subplot(gs[0, j])
        zm.plot(ax=ax, color=LAND, lw=0)
        g = osm[osm.date == d]
        g.plot(ax=ax, color=LINE, lw=np.where(g.voltage_kV >= 200, LW_HV, LW_LV))
        ax.set_title(label(d), loc="center", fontsize=FS)
        ax.set_anchor("S")
        ax.set_axis_off()

        # bar: today's model grid (line length = 100 %): mapped | existed, not mapped | not built yet
        bx = fig.add_subplot(gs[1, j])
        s = share.loc[d]
        bx.barh(0, s.mapped_pct, color=LINE, height=1)
        bx.barh(0, s.existed_not_mapped_pct, left=s.mapped_pct, color=GRID, height=1)
        if s.not_built_pct > 0:
            bx.barh(
                0,
                s.not_built_pct,
                left=s.mapped_pct + s.existed_not_mapped_pct,
                height=1,
                **future,
            )
        inside = s.mapped_pct > 30
        bx.text(
            s.mapped_pct - 2 if inside else s.mapped_pct + 2,
            0,
            f"{s.mapped_pct:.0f} %",
            va="center",
            ha="right" if inside else "left",
            fontsize=FS_NOTE,
            color="white" if inside else INK,
        )
        bx.set_xlim(0, 100)
        bx.set_ylim(-0.5, 0.5)
        bx.set_axis_off()
        pairs.append((ax, bx))

    # align each bar with the drawn extent of its map (maps keep their aspect ratio)
    fig.canvas.draw()
    for ax, bx in pairs:
        a, b = ax.get_position(), bx.get_position()
        bx.set_position([a.x0, b.y0, a.width, b.height])

    handles = [
        Line2D([], [], color=LINE, lw=LW_HV, label="220–330 kV"),
        Line2D([], [], color=LINE, lw=LW_LV, label="35–132 kV"),
        plt.Rectangle((0, 0), 1, 1, color=LINE, label="mapped"),
        plt.Rectangle((0, 0), 1, 1, color=GRID, label="existed, not mapped"),
        plt.Rectangle((0, 0), 1, 1, label="not built yet", **future),
    ]
    fig.legend(
        handles=handles,
        loc="lower center",
        ncol=5,
        bbox_to_anchor=(0.5, -0.12),
        fontsize=FS_NOTE,
        handlelength=2.2,
        columnspacing=2.5,
    )
    save(fig, out, "osm_maps")


# ---------------------------------------------------------------------------
# 2. Forecast curtailment and error per site
# ---------------------------------------------------------------------------


def read_curtailment(data: Path):
    c = pd.read_csv(
        data / "developer_curtailment.csv", dtype={"node": str, "grid_date": str}
    )
    # the reference: today's grid, the forecasts are scored against it
    today = c.grid_date.max()
    study = sorted(set(c.grid_date) - {today})
    return c, study, today


def developer_map(data: Path, out: Path):
    c, study, today = read_curtailment(data)
    fc = c.pivot(index="node", columns="grid_date", values="curtailment_pct")
    err = c.pivot(index="node", columns="grid_date", values="error_pp")
    regions = (
        gpd.read_file(data / "model_regions.geojson")
        .astype({"node": str})
        .set_index("node")
    )
    grid = gpd.read_file(data / "model_lines.geojson")

    halo = [pe.withStroke(linewidth=3.2, foreground="white")]
    halo_thin = [pe.withStroke(linewidth=2.2, foreground="white")]

    def draw_grid(ax, d):
        """Lines known at date d in LINE; lines that existed but were unmapped as dark dashes. White halo
        keeps both readable on any fill colour."""
        known = (
            np.ones(len(grid), bool)
            if d == today
            else grid[f"known_{d}"].values.astype(bool)
        )
        hv = (grid.v_nom_kV >= 220).values
        for sel, lw, h in [(known & ~hv, LW_LV, halo_thin), (known & hv, LW_HV, halo)]:
            if sel.any():
                grid[sel].plot(ax=ax, color=LINE, lw=lw, path_effects=h, zorder=3)
        if (~known).any():
            grid[~known].plot(
                ax=ax,
                color=INK,
                lw=1.2,
                linestyle=(0, (2.2, 1.6)),
                path_effects=halo_thin,
                zorder=4,
            )

    # fills stay mid-tone at the top end so dark lines remain visible on them
    seq = mcolors.LinearSegmentedColormap.from_list(
        "s", ["#fbf3ee", "#f5b48f", ORANGE, "#c4501f"]
    )
    div = mcolors.LinearSegmentedColormap.from_list(
        "d", ["#5b9be6", "#f7f6f3", "#ef8a5c"]
    )
    seq_norm = mcolors.Normalize(0, 50)
    div_norm = mcolors.TwoSlopeNorm(vmin=-20, vcenter=0, vmax=60)
    # no visible borders; a face-coloured edge avoids hairline seams
    edge = dict(edgecolor="face", lw=0.3)

    cols = study + [today]
    ns = len(study)
    # study maps | gap | reference map | gap | colorbar
    ratios = [1] * ns + [0.1, 1, 0.1, 0.04]
    fig = plt.figure(figsize=(14 * sum(ratios) / 4.24, 7.2))
    gs = fig.add_gridspec(
        2,
        len(ratios),
        width_ratios=ratios,
        hspace=0.08,
        wspace=0.0,
        left=0.01,
        right=0.93,
        top=0.94,
        bottom=0.1,
    )
    axes = np.array(
        [[fig.add_subplot(gs[r, k]) for k in [*range(ns), ns + 1]] for r in (0, 1)]
    )
    cax = [fig.add_subplot(gs[r, ns + 3]) for r in (0, 1)]
    for j, d in enumerate(cols):
        ref = d == today
        top, bot = axes[0, j], axes[1, j]
        regions.assign(val=fc[d]).plot(
            ax=top, column="val", cmap=seq, norm=seq_norm, **edge
        )
        draw_grid(top, d)
        top.set_title(
            (
                f"Reality: {label(d)} OSM grid"
                if ref
                else f"Forecast with {label(d)} OSM grid"
            ),
            loc="center",
            fontsize=FS,
            color=INK,
            fontweight="bold" if ref else "normal",
        )
        regions.assign(val=err[d]).plot(
            ax=bot, column="val", cmap=div, norm=div_norm, **edge
        )
        draw_grid(bot, d)
        bot.set_title(
            "Error: zero by definition" if ref else f"Error with {label(d)} OSM grid",
            loc="center",
            fontsize=FS,
            color=INK,
            fontweight="bold" if ref else "normal",
        )
    for ax in axes.flat:
        ax.set_axis_off()
        ax.set_aspect("equal")
    for ax in axes.flat:  # same extent in all map panels
        ax.set_xlim(axes[0, 0].get_xlim())
        ax.set_ylim(axes[0, 0].get_ylim())

    fig.colorbar(
        plt.cm.ScalarMappable(seq_norm, seq), cax=cax[0], extend="max"
    ).set_label("Curtailment of a new\n200 MW plant [%]")
    fig.colorbar(
        plt.cm.ScalarMappable(div_norm, div), cax=cax[1], extend="both"
    ).set_label("Forecast − true\ncurtailment [pp]")
    fig.legend(
        handles=[
            Line2D(
                [],
                [],
                color=LINE,
                lw=LW_HV,
                label="line in OSM at that date (≥ 220 kV)",
            ),
            Line2D(
                [],
                [],
                color=LINE,
                lw=LW_LV,
                label="line in OSM at that date (< 220 kV)",
            ),
            Line2D(
                [],
                [],
                color=INK,
                lw=1.2,
                ls=(0, (2.2, 1.6)),
                label="line that existed but was missing from OSM",
            ),
        ],
        loc="lower left",
        ncol=3,
        fontsize=FS_NOTE,
        bbox_to_anchor=(0.02, 0.02),
    )
    # shade the reference column (positions are final only after the aspect is applied)
    fig.canvas.draw()
    b0, b1 = axes[0, -1].get_position(), axes[1, -1].get_position()
    fig.patches.append(
        plt.Rectangle(
            (b0.x0 - 0.01, b1.y0 - 0.02),
            b0.width + 0.02,
            b0.y1 - b1.y0 + 0.07,
            transform=fig.transFigure,
            color=GRID,
            alpha=0.5,
            lw=0,
            zorder=-1,
        )
    )
    save(fig, out, "developer_map")


# ---------------------------------------------------------------------------
# 3. Regret of the go / no-go decision
# ---------------------------------------------------------------------------


def developer_regret(data: Path, out: Path):
    c, study, today = read_curtailment(data)
    regret = pd.read_csv(data / "developer_regret.csv", index_col=0)
    ramp = mcolors.LinearSegmentedColormap.from_list("b", ["#bcd6f5", BLUE, "#0b2f5c"])
    # colours by date, as in osm_maps
    dates = pd.read_csv(data / "osm_grid_share.csv").date.tolist()
    scol = {d: mcolors.to_hex(ramp(i / (len(dates) - 1))) for i, d in enumerate(dates)}

    # top: how the regret arises with the oldest map, one row per site, at an example break-even CX
    oldest, CX, XMAX, BAR = study[0], 15.0, 40, "#cfcdc7"
    fc = c.pivot(index="node", columns="grid_date", values="curtailment_pct")
    o = (
        pd.DataFrame({"t": fc[today], "f": fc[oldest]})
        .sort_values(["f", "t"])
        .reset_index(drop=True)
    )
    N = len(o)
    rej = (o.t <= CX) & (o.f > CX)
    pct = plt.FuncFormatter(lambda v, _: f"{v:.0f} %")

    fig, (a, b) = plt.subplots(
        2,
        1,
        figsize=(8, 9.2),
        sharex=True,
        gridspec_kw=dict(height_ratios=[1.15, 1], hspace=0.07),
    )
    for i, r in o.iterrows():
        lo, hi = sorted([r.t, min(r.f, XMAX)])
        a.plot([lo, hi], [i, i], color=BAR, lw=1.4, solid_capstyle="butt")
        if r.f > XMAX:  # forecast off the chart: bar fades out past the axis
            for k, x0 in enumerate(np.linspace(XMAX, XMAX + 1.8, 10)):
                a.plot(
                    [x0, x0 + 0.18],
                    [i, i],
                    color=BAR,
                    lw=1.4,
                    alpha=1 - k / 10,
                    solid_capstyle="butt",
                    clip_on=False,
                )
        if rej[i]:
            a.plot(
                [r.t, CX], [i, i], color=ORANGE, lw=1.4, solid_capstyle="butt", zorder=2
            )
    a.scatter(o.t, o.index, s=8, color=INK, zorder=3, lw=0)
    a.scatter(
        o.f[o.f <= XMAX],
        o.index[o.f <= XMAX],
        s=14,
        marker="|",
        color=INK2,
        zorder=3,
        lw=0.9,
    )
    a.axvline(CX, color=INK, lw=1, ls=(0, (4, 3)), zorder=4)
    a.set_ylim(-1, N + 1)
    a.set_yticks([])
    a.grid(axis="y", visible=False)
    a.spines["left"].set_visible(False)
    a.set_ylabel("Candidate sites sorted by\nforecast curtailment")
    # direct labels (no legend), each pointing at one example element
    arw = dict(arrowstyle="->", lw=0.8, shrinkA=2, shrinkB=3)
    i = 10  # a real-curtailment dot among the low ones at the bottom
    a.annotate(
        "real curtailment\n(today's grid)",
        (o.t[i], i),
        xytext=(6, i),
        ha="left",
        va="center",
        fontsize=FS_NOTE,
        color=INK2,
        arrowprops=dict(arw, color=INK2),
    )
    i = o.index[o.f <= 30.5].max()  # the highest forecast tick up to ~30 %
    a.annotate(
        f"forecast with the\n{label(oldest)} OSM grid",
        (o.f[i], i),
        xytext=(32, 47),
        ha="left",
        va="center",
        fontsize=FS_NOTE,
        color=INK2,
        arrowprops=dict(arw, color=INK2),
    )
    if rej.any():
        i = o.index[rej].max()  # topmost wrongly rejected site
        a.annotate(
            "margin lost by a wrongly rejected site",
            (max(8.0, o.t[i] + 1), i),  # a point on its orange segment
            xytext=(0, N + 8),
            ha="left",
            va="center",
            fontsize=FS_NOTE,
            color=ORANGE,
            annotation_clip=False,
            arrowprops=dict(arw, color=ORANGE),
        )

    # bottom: regret over all break-even values, per data version
    X = regret.index.values
    curves = {d: regret[f"regret_pct_{d}"] for d in study}
    YMAX = max(8.5, 1.05 * max(curves[d].max() for d in study))
    for d in study:
        b.plot(X, curves[d], color=scol[d], lw=2.2 if d == oldest else 1.5, zorder=3)
    # end labels: nudge apart curves that end close together
    ends = sorted(study, key=lambda d: curves[d].iloc[-1])
    dy = {}
    for lo, hi in zip(ends, ends[1:]):
        if curves[hi].iloc[-1] - curves[lo].iloc[-1] < 0.05 * YMAX:
            dy[lo], dy[hi] = -5, 5
    for d in study:
        b.annotate(
            f"{label(d)} OSM grid",
            (X[-1], curves[d].iloc[-1]),
            xytext=(6, dy.get(d, 0)),
            textcoords="offset points",
            va="center",
            fontsize=FS_NOTE,
            color=scol[d],
        )
    b.axvline(CX, color=INK, lw=1, ls=(0, (4, 3)))
    y = curves[oldest].iloc[np.argmin(np.abs(X - CX))]
    b.plot([CX], [y], "o", color=ORANGE, ms=5, zorder=4)
    b.annotate(
        "sum of the orange margins\ndivided by number of sites",
        (CX, y),
        xytext=(-10, 28),
        textcoords="offset points",
        ha="right",
        va="bottom",
        fontsize=FS_NOTE,
        color=ORANGE,
        arrowprops=dict(arw, color=ORANGE),
    )
    b.text(
        CX - 0.4,
        YMAX - 0.1,
        f"example:\n$C$ = {CX:.0f} %",
        ha="right",
        va="top",
        fontsize=FS_NOTE,
        color=INK2,
    )
    b.set_xlim(0, XMAX)
    b.set_ylim(0, YMAX)
    b.xaxis.set_major_formatter(pct)
    b.yaxis.set_major_formatter(pct)
    b.set_xlabel("Break-even curtailment $C$")
    b.set_ylabel(
        "Average regret over candidate sites\n[% of a plant's potential annual revenue]"
    )
    save(fig, out, "developer_regret")


def main(data: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    osm_maps(data, out)
    developer_map(data, out)
    developer_regret(data, out)


if __name__ == "__main__":
    if "snakemake" in globals():
        sm = snakemake  # noqa: F821
        main(Path(sm.params.data), Path(sm.params.out))
    else:
        here = Path(__file__).resolve().parents[1]
        ap = argparse.ArgumentParser(
            description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
        )
        ap.add_argument("--data", type=Path, default=here / "figure_data")
        ap.add_argument("--out", type=Path, default=here / "figures")
        a = ap.parse_args()
        main(a.data, a.out)
