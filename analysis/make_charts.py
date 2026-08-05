"""Render the headline figures as PNGs for the README.

The Power BI report is the deliverable; this script exists so the repository
shows its results without requiring Power BI Desktop, and so the numbers in the
README can be regenerated rather than typed by hand.

    python analysis/make_charts.py
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import matplotlib
matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd

INK = "#1c1c1c"
ACCENT = "#1f4e79"
WARN = "#98211f"
MUTED = "#9aa5b1"


def style_axes(ax) -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(MUTED)
    ax.tick_params(colors=INK, labelsize=9)
    ax.yaxis.grid(True, color="#e8e8e8", linewidth=.8)
    ax.set_axisbelow(True)


def otif_trend(con: sqlite3.Connection, outdir: Path) -> pd.DataFrame:
    df = pd.read_sql(
        "SELECT order_year_month, otif_pct, orders FROM v_otif_monthly "
        "ORDER BY order_year_month", con
    )
    df = df[df["orders"] >= 60]           # drop the partially reported current month

    fig, ax = plt.subplots(figsize=(9, 3.6), dpi=140)
    ax.plot(df["order_year_month"], df["otif_pct"], color=ACCENT, linewidth=2,
            marker="o", markersize=3.5)
    ax.axhline(90, color=WARN, linestyle="--", linewidth=1)
    ax.text(0.2, 91, "target 90%", color=WARN, fontsize=8)
    ax.set_title("On-time-in-full delivery rate by order month", fontsize=11,
                 color=INK, loc="left", pad=12)
    ax.set_ylabel("OTIF %", fontsize=9)
    ax.set_ylim(0, 100)
    plt.xticks(rotation=45, ha="right")
    style_axes(ax)
    fig.tight_layout()
    fig.savefig(outdir / "otif_trend.png")
    plt.close(fig)
    return df


def supplier_scatter(con: sqlite3.Connection, outdir: Path) -> pd.DataFrame:
    df = pd.read_sql(
        "SELECT supplier_name, country, spend_eur / 1000.0 AS spend_k, otif_pct, "
        "avg_lead_time_days FROM v_supplier_scorecard", con
    )

    fig, ax = plt.subplots(figsize=(7.6, 4.6), dpi=140)
    at_risk = df["otif_pct"] < 90
    ax.scatter(df.loc[~at_risk, "otif_pct"], df.loc[~at_risk, "spend_k"],
               s=df.loc[~at_risk, "avg_lead_time_days"] * 5, alpha=.55,
               color=ACCENT, edgecolor="white", linewidth=.6, label="OTIF at or above 90%")
    ax.scatter(df.loc[at_risk, "otif_pct"], df.loc[at_risk, "spend_k"],
               s=df.loc[at_risk, "avg_lead_time_days"] * 5, alpha=.65,
               color=WARN, edgecolor="white", linewidth=.6, label="below 90%")
    ax.axvline(90, color=MUTED, linestyle="--", linewidth=1)

    worst = df.nsmallest(3, "otif_pct")
    for _, row in worst.iterrows():
        ax.annotate(f"{row['supplier_name']} ({row['country']})",
                    (row["otif_pct"], row["spend_k"]),
                    textcoords="offset points", xytext=(8, 6), fontsize=7.5, color=INK)

    ax.set_title("Spend against service level, bubble size = average lead time",
                 fontsize=11, color=INK, loc="left", pad=12)
    ax.set_xlabel("OTIF %", fontsize=9)
    ax.set_ylabel("spend, EUR thousand", fontsize=9)
    ax.legend(frameon=False, fontsize=8, loc="upper left")
    style_axes(ax)
    fig.tight_layout()
    fig.savefig(outdir / "supplier_scorecard.png")
    plt.close(fig)
    return df


def expiry_risk(con: sqlite3.Connection, outdir: Path) -> pd.DataFrame:
    df = pd.read_sql(
        "SELECT expiry_bucket, product_category, SUM(stock_value_eur) / 1000.0 AS value_k "
        "FROM v_expiry_risk WHERE qc_status = 'released' "
        "GROUP BY 1, 2 ORDER BY 1", con
    )
    pivot = df.pivot_table(index="expiry_bucket", columns="product_category",
                           values="value_k", aggfunc="sum").fillna(0)

    fig, ax = plt.subplots(figsize=(8.4, 4.2), dpi=140)
    bottom = pd.Series(0.0, index=pivot.index)
    palette = ["#1f4e79", "#3d7ab8", "#6fa8dc", "#a8c8e8", "#d6e4f0"]
    for column, colour in zip(pivot.columns, palette):
        ax.bar(pivot.index, pivot[column], bottom=bottom, label=column,
               color=colour, edgecolor="white", linewidth=.7)
        bottom += pivot[column]

    ax.set_title("Released stock value by remaining shelf life", fontsize=11,
                 color=INK, loc="left", pad=12)
    ax.set_ylabel("stock value, EUR thousand", fontsize=9)
    ax.legend(frameon=False, fontsize=8, ncol=3)
    plt.xticks(rotation=15, ha="right")
    style_axes(ax)
    fig.tight_layout()
    fig.savefig(outdir / "expiry_risk.png")
    plt.close(fig)
    return pivot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="warehouse.db")
    parser.add_argument("--outdir", default="docs/img")
    args = parser.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(args.db) as con:
        trend = otif_trend(con, outdir)
        suppliers = supplier_scatter(con, outdir)
        buckets = expiry_risk(con, outdir)

        headline = pd.read_sql(
            "SELECT ROUND(100.0 * AVG(is_otif), 1) AS otif_pct, "
            "ROUND(AVG(lead_time_days), 1) AS avg_lead, "
            "COUNT(*) AS delivered "
            "FROM v_purchase_orders WHERE po_status = 'delivered'", con
        ).iloc[0]

    at_risk = suppliers[suppliers["otif_pct"] < 90]
    print(f"delivered orders ........ {int(headline['delivered'])}")
    print(f"OTIF .................... {headline['otif_pct']}%")
    print(f"average lead time ....... {headline['avg_lead']} days")
    print(f"suppliers below 90% OTIF  {len(at_risk)} of {len(suppliers)} "
          f"carrying EUR {at_risk['spend_k'].sum():,.0f}k of spend")
    print(f"stock expiring <= 90 days EUR {buckets.loc['1 within 90 days'].sum():,.0f}k")
    print(f"already expired ......... EUR {buckets.loc['0 expired'].sum():,.0f}k")
    print(f"charts written to ....... {outdir}")


if __name__ == "__main__":
    main()
