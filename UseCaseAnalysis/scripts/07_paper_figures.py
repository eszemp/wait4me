"""Step 07: figures for the AGILE paper, sized for the two-column template.

Writes data/output/figures/paper/fig{2..6}_*.pdf (+ .png previews), numbered as in the paper:
  fig2_buffer_headway_regions  buffer x headway of the outgoing service, one matrix per region (full width)
  fig3_map_opportunities       share of low-buffer transfers that are Wait4Me opportunities (column width)
  fig4_hold_saved_lost         time saved vs. lost per hold of 1-5 min, by region             (column width)
  fig4b_hold_flow_example      stylised example: where which time is saved and lost           (full width)
  fig5_tradeoff                share where waiting pays off                                   (column width)
  fig6_potential_histogram     stations by time saved per day, by region                      (column width)

Wait4Me opportunity (called "vulnerable" in the tables): a low-buffer transfer (b <= 3 min) whose
miss costs >= 30 min or has no alternative that day.
Regions: BFS municipal typology of the station's main stop (station_region, step 06).
No in-plot titles (the captions say it). Key numbers for the text are printed. Requires steps 01-06.

Usage
  python 07_paper_figures.py
"""
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D

import config
from lib.db import connect

OUT = config.DATA_DIR / "output" / "figures" / "paper"
COL_W = 3.27      # inch, one column (~83 mm)
FULL_W = 6.85     # inch, both columns (~174 mm)
D = 3             # feeder delay [min]
MIN_LOW = 10      # min. low-buffer transfers per station for Fig. 3

plt.rcParams.update({
    "font.family": "serif",
    "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
    "mathtext.fontset": "stix",
    "font.size": 7,
    "axes.labelsize": 7,
    "xtick.labelsize": 6.5,
    "ytick.labelsize": 6.5,
    "legend.fontsize": 6.5,
    "axes.linewidth": 0.5,
    "xtick.major.width": 0.5,
    "ytick.major.width": 0.5,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "pdf.fonttype": 42,
})

HW_ORDER = ["h<10m", "h10-30m", "h30-60m", "h60m+", "h_none"]
HW_LABELS = ["<10", "10–30", "30–60", "≥60", "none"]
BUF_ORDER = ["<1m", "1-3m", "3-5m", "5-10m", "10-20m", "20m+"]
BUF_LABELS = ["<1", "1–3", "3–5", "5–10", "10–20", "≥20"]
REGIONS = config.REGION_ORDER
REGION_COLORS = {"urban": "#3b5b92", "periurban": "#7aa6c2", "rural centre": "#d99a3d", "rural": "#8c5a2b"}
NO_NEXT_MIN = config.NO_NEXT_SERVICE_PENALTY_MIN
SAVED_COLOR, LOST_COLOR = "#4a9b5a", "#c8453a"


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / f"{name}.pdf", bbox_inches="tight", pad_inches=0.02)
    fig.savefig(OUT / f"{name}.png", dpi=300, bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)
    print("written", OUT / f"{name}.pdf")


def base_map(ax, stations, dot=0.15):
    ax.scatter(stations.x_lv95, stations.y_lv95, s=dot, c="#cfcfcf", linewidths=0, zorder=0, rasterized=True)
    ax.set_aspect("equal")
    ax.set_xticks([]); ax.set_yticks([])
    for side in ax.spines.values():
        side.set_visible(False)


def label(ax, df, value, n, fontsize, min_dist_m):
    """Label the top-n stations, skipping any within min_dist_m of an already labelled one.

    Labels east of Zürich go to the left of the point, so they stay inside the map.
    """
    placed = []
    for r in df.sort_values(value, ascending=False).itertuples():
        if len(placed) >= n:
            break
        if any(np.hypot(r.x_lv95 - x, r.y_lv95 - y) < min_dist_m for x, y in placed):
            continue
        placed.append((r.x_lv95, r.y_lv95))
        right = r.x_lv95 < 2_700_000
        ax.annotate(r.cluster_name, (r.x_lv95, r.y_lv95), fontsize=fontsize,
                    xytext=(3 if right else -3, 3), textcoords="offset points",
                    ha="left" if right else "right", zorder=5,
                    bbox=dict(boxstyle="square,pad=0.05", fc="white", ec="none", alpha=0.7))


def colorbar(fig, ax, mappable, text, width):
    cb = fig.colorbar(mappable, ax=ax, orientation="horizontal", fraction=0.05, pad=0.02, aspect=40 if width > 4 else 30)
    cb.set_label(text)
    cb.outline.set_linewidth(0.4)
    return cb


# --------------------------------------------------------------------------------------
def fig2(con):
    """Buffer x headway matrix, one panel per region, each as share of the region's transfers."""
    df = con.execute("""
        SELECT r.region, p.buffer_bin, p.headway_bin, count(*) AS n
        FROM transfer_pairs_enriched p JOIN station_region r USING (cluster_id)
        WHERE p.match_mode = 'all_services' GROUP BY ALL
    """).df()
    shares, totals = {}, {}
    for reg in REGIONS:
        m = (df[df.region == reg].pivot(index="buffer_bin", columns="headway_bin", values="n")
             .reindex(index=BUF_ORDER, columns=HW_ORDER).fillna(0))
        totals[reg] = int(m.values.sum())
        shares[reg] = 100 * m / m.values.sum()
    vmax = max(s.values.max() for s in shares.values())

    fig, axes = plt.subplots(1, len(REGIONS), figsize=(FULL_W, 1.95), sharey=True,
                             gridspec_kw={"wspace": 0.08})
    for ax, reg in zip(axes, REGIONS):
        sh = shares[reg]
        im = ax.imshow(sh.values, cmap="Blues", vmin=0, vmax=vmax, aspect="auto")
        for i in range(sh.shape[0]):
            for j in range(sh.shape[1]):
                v = sh.iat[i, j]
                ax.text(j, i, f"{v:.1f}", ha="center", va="center", fontsize=5.5,
                        color="white" if v > vmax * 0.6 else "black")
        ax.add_patch(plt.Rectangle((1.5, -0.5), 3, 2, fill=False, ec="#d62728", lw=1.0))
        ax.set_xticks(range(len(HW_ORDER)), HW_LABELS, fontsize=5.5)
        ax.set_yticks(range(len(BUF_ORDER)), BUF_LABELS)
        ax.tick_params(length=0)
        for side in ax.spines.values():
            side.set_visible(False)
        ax.set_title(f"{reg} ({fmt_n(totals[reg])} transfers)", fontsize=7, pad=3)
    axes[0].set_ylabel("buffer [min]")
    fig.supxlabel("headway of the outgoing service [min]", fontsize=7, y=-0.06)
    cb = fig.colorbar(im, ax=axes, fraction=0.02, pad=0.015)
    cb.set_label("% of the region's transfers"); cb.outline.set_linewidth(0.4)
    save(fig, "fig2_buffer_headway_regions")

    print("Fig. 2 per region:")
    for reg in REGIONS:
        sh = shares[reg]
        low = sh.loc[["<1m", "1-3m"]].values.sum()
        box = sh.loc[["<1m", "1-3m"], ["h30-60m", "h60m+", "h_none"]].values.sum()
        frequent = sh.loc[["<1m", "1-3m"], "h<10m"].sum()
        print(f"  {reg:13s} transfers {totals[reg]:>9,d}  buffer<=3: {low:5.1f}%  "
              f"red box: {box:4.1f}% (= {100 * box / low:4.1f}% of the low-buffer ones)  "
              f"low buffer + headway<10: {frequent:4.1f}%")


def fmt_n(n):
    return f"{n / 1e6:.2f} M" if n >= 1e6 else f"{n / 1e3:.0f}k"


def size_legend(ax, values, scale, vmax, loc="lower left", title=None):
    handles = [Line2D([], [], ls="none", marker="o", markersize=np.sqrt(1 + scale * np.sqrt(v / vmax)),
                      markerfacecolor="white", markeredgecolor="#333333", markeredgewidth=0.4)
               for v in values]
    labels = [f"{v:,}".replace(",", "'") for v in values]
    leg = ax.legend(handles, labels, loc=loc, frameon=False, title=title, title_fontsize=6, fontsize=6,
                    handletextpad=0.2, labelspacing=0.6, borderpad=0.2)
    leg._legend_box.align = "left"


def fig3(con, stations):
    st = con.execute("""
        SELECT s.cluster_name, s.n_low_buffer, s.n_vulnerable, s.vulnerable_share, c.x_lv95, c.y_lv95
        FROM station_metrics s JOIN clusters c USING (cluster_id)
        WHERE match_mode = 'all_services' AND n_low_buffer >= ?
    """, [MIN_LOW]).df().sort_values("n_low_buffer")
    smax, vmax = 28, st.n_low_buffer.max()
    fig, ax = plt.subplots(figsize=(COL_W, COL_W * 0.72))
    base_map(ax, stations, dot=0.15)
    sc = ax.scatter(st.x_lv95, st.y_lv95, s=1 + smax * np.sqrt(st.n_low_buffer / vmax),
                    c=100 * st.vulnerable_share, cmap="RdYlGn_r", vmin=0, vmax=100,
                    linewidths=0.15, edgecolors="#333333", zorder=2)
    label(ax, st, "n_vulnerable", 5, 5.5, 40_000)
    size_legend(ax, [100, 1_000, 10_000, 50_000], smax, vmax, loc="lower right",
                title="low-buffer\ntransfers")
    colorbar(fig, ax, sc, "Wait4Me opportunities among low-buffer transfers [%]", COL_W)
    save(fig, "fig3_map_opportunities")


def fig4(con):
    """Cumulative time saved vs. lost per hold, by region of the holding station.

    Every transfer opportunity is assumed to need a hold of h minutes once:
      saved  headway of the held (outgoing) service - h, for the waited-for passenger
      lost   mean over the next 20 downstream stations of the headways of the connections the
             hold breaks there (0 for connections still made and stations without transfers)
    """
    df = con.execute(f"""
        SELECT r.region, hi.h, count(*) AS n,
               sum(coalesce(p.headway_after_s / 60, {NO_NEXT_MIN}) - hi.h) / 60 AS saved_h,
               sum(hi.lost_hw_per_stop_min) / 60 AS lost_h
        FROM transfer_pairs p
        JOIN station_region r USING (cluster_id)
        JOIN hold_impact hi ON hi.dep_id = p.dep_id
        WHERE p.match_mode = 'all_services' AND r.region <> 'abroad'
        GROUP BY ALL ORDER BY ALL
    """).df()

    fig, axes = plt.subplots(2, 2, figsize=(COL_W, 2.9), gridspec_kw={"hspace": 0.5, "wspace": 0.38})
    w = 0.38
    for ax, reg in zip(axes.flat, REGIONS):
        d = df[df.region == reg]
        ax.bar(d.h - w / 2, d.saved_h / 1e3, w, color=SAVED_COLOR, label="saved (waited-for passenger)")
        ax.bar(d.h + w / 2, d.lost_h / 1e3, w, color=LOST_COLOR, label="lost (downstream, mean per stop)")
        ax.set_title(f"{reg} ({fmt_n(d.n.iloc[0])} transfers)", fontsize=7, pad=2)
        ax.set_xticks(range(1, 6))
        ax.set_xlim(0.4, 5.6)
    for ax in axes[1]:
        ax.set_xlabel("hold h [min]")
    for ax in axes[:, 0]:
        ax.set_ylabel("cumulative time [1000 h]")
    h, l = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.5, 1.03), fontsize=6,
               handlelength=1, columnspacing=1)
    save(fig, "fig4_hold_saved_lost")

    print("Fig. 4: cumulative saved / lost [1000 h] and ratio saved/lost")
    df["ratio"] = df.saved_h / df.lost_h
    print((df.assign(saved_kh=df.saved_h / 1e3, lost_kh=df.lost_h / 1e3)
           [["region", "h", "n", "saved_kh", "lost_kh", "ratio"]].round(2).to_string(index=False)))


def fig4b():
    """Stylised example of one hold: who saves and who loses which time, and where."""
    fig, ax = plt.subplots(figsize=(FULL_W, 2.35))
    ax.set_xlim(-0.6, 12.6); ax.set_ylim(-4.35, 1.75)
    ax.axis("off")

    h = 3
    xs = [1.0, 3.6, 6.1, 8.6, 10.4]         # S, S1 .. S4
    names = ["S", "S1", "S2", "S3", "S4"]
    # service B
    ax.plot([xs[0], xs[-1] + 0.5], [0, 0], color="#333333", lw=2.2, zorder=1, solid_capstyle="butt")
    ax.annotate("", xy=(xs[-1] + 0.65, 0), xytext=(xs[-1] + 0.45, 0),
                arrowprops=dict(arrowstyle="-|>", color="#333333", lw=1.2))
    ax.text(xs[-1] + 0.8, 0, "… up to the\nnext 20 stops", fontsize=6, ha="left", va="center", color="#555555")
    for x, n in zip(xs, names):
        ax.plot(x, 0, "o", ms=7, mfc="white", mec="#333333", mew=1.2, zorder=3)
        ax.text(x, 0.22, n, ha="center", va="bottom", fontsize=7, fontweight="bold")
    ax.text((xs[0] + xs[1]) / 2, 0.12, f"service B: held {h} min at S,\nruns {h} min late downstream",
            ha="center", va="bottom", fontsize=6, color="#333333")

    # feeder A and the waited-for passenger at S
    ax.annotate("", xy=(xs[0] - 0.1, 0.1), xytext=(-0.5, 1.15),
                arrowprops=dict(arrowstyle="-|>", color="#777777", lw=1.4, ls="--"))
    ax.text(-0.5, 1.3, "feeder A, 3 min late", fontsize=6.5, ha="left", va="bottom", color="#555555")
    ax.text(xs[0], -0.45, "waited-for passenger\n(A → B) catches B",
            ha="center", va="top", fontsize=6.5)
    ax.text(xs[0], -1.2, f"saved: headway(B) − h\n= 30 − {h} = 27 min",
            ha="center", va="top", fontsize=6.5, color=SAVED_COLOR, fontweight="bold")

    # downstream transfers: (stop index, line, buffer, headway)
    transfers = {1: [("C", 5, 15)], 2: [("D", 1, 30), ("E", 2, 15)], 3: [], 4: [("F", 4, 60)]}
    per_stop = []
    for i in range(1, 5):
        x = xs[i]
        lost = 0
        if not transfers[i]:
            ax.text(x + 0.2, -1.1, "no transfers", ha="center", va="top", fontsize=6, color="#777777")
        for k, (line, b, hw) in enumerate(transfers[i]):
            y = -0.6 - 0.95 * k
            missed = b < h
            col = LOST_COLOR if missed else SAVED_COLOR
            lost += hw if missed else 0
            ax.annotate("", xy=(x + 0.35, y - 0.35), xytext=(x, -0.1),
                        arrowprops=dict(arrowstyle="-|>", color=col, lw=0.9,
                                        connectionstyle="arc3,rad=0.25"))
            outcome = f"missed: +{hw} min\n(headway {line})" if missed else "made: 0 min"
            ax.text(x + 0.42, y - 0.35, f"B → {line}, buffer {b} min\n{outcome}", ha="left", va="center",
                    fontsize=5.8, color=col)
        per_stop.append(lost)
        ax.text(x, -2.65, f"{lost} min", ha="center", va="center", fontsize=6.5,
                bbox=dict(boxstyle="round,pad=0.25", fc="#fbe9e7" if lost else "#f2f2f2", ec="none"))
    ax.text(xs[1] - 1.1, -2.65, "lost at stop:", ha="right", va="center", fontsize=6.5)
    mean = sum(per_stop) / len(per_stop)
    ax.text((xs[1] + xs[4]) / 2, -3.35,
            f"lost downstream: mean over stops = ({' + '.join(map(str, per_stop))}) / {len(per_stop)} "
            f"= {mean:.1f} min",
            ha="center", va="center", fontsize=6.5, color=LOST_COLOR, fontweight="bold")
    ax.text((xs[1] + xs[4]) / 2, -3.95,
            f"waiting pays off if saved > lost:  27 min > {mean:.1f} min",
            ha="center", va="center", fontsize=6.5)
    save(fig, "fig4b_hold_flow_example")


def fig5(con):
    by_hw = con.execute("""
        SELECT headway_bin, avg(worth_waiting::INT) AS share FROM wait_scenarios
        WHERE feeder_delay_min = ? GROUP BY 1
    """, [D]).df().set_index("headway_bin").reindex(HW_ORDER)
    grid = con.execute("""
        SELECT app_rating, headway_bin, avg(worth_waiting::INT) AS share FROM wait_scenarios
        WHERE feeder_delay_min = ? GROUP BY ALL
    """, [D]).df().pivot(index="app_rating", columns="headway_bin", values="share").reindex(
        index=["small", "medium", "large"], columns=HW_ORDER)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(COL_W, 3.4), gridspec_kw={"hspace": 0.55, "height_ratios": [1, 0.9]})
    bars = ax1.bar(range(len(HW_ORDER)), 100 * by_hw.share, color="tab:blue", width=0.65)
    for b, v in zip(bars, 100 * by_hw.share):
        ax1.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.0f}", ha="center", va="bottom", fontsize=6)
    ax1.set_xticks(range(len(HW_ORDER)), HW_LABELS)
    ax1.set(xlabel="headway of the outgoing service [min]", ylabel="waiting pays off [%]", ylim=(0, 65))
    ax1.text(-0.2, 1.05, "(a)", transform=ax1.transAxes, fontsize=7, fontweight="bold")

    im = ax2.imshow(100 * grid.values, cmap="RdYlGn", vmin=0, vmax=100, aspect="auto")
    ax2.set_xticks(range(len(HW_ORDER)), HW_LABELS)
    ax2.set_yticks(range(3), ["small", "medium", "large"])
    for i in range(3):
        for j in range(len(HW_ORDER)):
            v = grid.iat[i, j]
            if not np.isnan(v):
                ax2.text(j, i, f"{100 * v:.0f}", ha="center", va="center", fontsize=6.5)
    ax2.set(xlabel="headway of the outgoing service [min]", ylabel="app rating of the hold")
    ax2.tick_params(length=0)
    for side in ax2.spines.values():
        side.set_visible(False)
    ax2.text(-0.2, 1.05, "(b)", transform=ax2.transAxes, fontsize=7, fontweight="bold")
    cb = fig.colorbar(im, ax=ax2, fraction=0.05, pad=0.03)
    cb.set_label("waiting pays off [%]"); cb.outline.set_linewidth(0.4)
    save(fig, "fig5_tradeoff")


def fig6(con):
    """Histogram of stations by time saved per day (feeder 3 min late), stacked by region."""
    pot = con.execute("""
        SELECT w.cluster_id, r.region, sum(benefit_min) FILTER (WHERE worth_waiting) / 60 AS saved_h
        FROM wait_scenarios w JOIN station_region r USING (cluster_id)
        WHERE feeder_delay_min = ? AND r.region <> 'abroad'
        GROUP BY ALL HAVING sum(benefit_min) FILTER (WHERE worth_waiting) > 0
    """, [D]).df()
    bins = np.logspace(-1.5, 3.25, 20)
    fig, ax = plt.subplots(figsize=(COL_W, 1.9))
    ax.hist([pot.saved_h[pot.region == r] for r in REGIONS], bins=bins, stacked=True,
            color=[REGION_COLORS[r] for r in REGIONS], label=REGIONS, edgecolor="white", linewidth=0.3)
    ax.set_xscale("log")
    ax.set(xlabel="time saved per station and day [h] (log scale)", ylabel="stations")
    ax.legend(frameon=False, loc="upper right")
    save(fig, "fig6_potential_histogram")

    tot = pot.saved_h.sum()
    print("Fig. 6 per region: stations, time saved [h], share of total, median per station [h]")
    for r in REGIONS:
        s = pot.saved_h[pot.region == r]
        print(f"  {r:13s} {len(s):5d} {s.sum():9.0f} {100 * s.sum() / tot:5.1f}% {s.median():7.2f}")
    print(f"  stations with >= 100 h: {(pot.saved_h >= 100).sum()}, < 1 h: {(pot.saved_h < 1).sum()}")


def main():
    con = connect(read_only=True)
    stations = con.execute("SELECT x_lv95, y_lv95 FROM clusters").df()
    fig2(con)
    fig3(con, stations)
    fig4(con)
    fig4b()
    fig5(con)
    fig6(con)
    con.close()


if __name__ == "__main__":
    main()
