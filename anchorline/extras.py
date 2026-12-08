"""Extra diagnostics: does sentiment/category carry any signal? gross vs net; subgroup scan with Holm correction."""
import numpy as np
import pandas as pd

from . import data
from .common import OUT
from .stats import assign_split, cluster_boot, holm


def main():
    feats = pd.read_parquet(OUT / "_cands_features.parquet")[["event_id", "source", "sentiment", "event_category", "event_subcategory",
                                                               "news_score", "event_time_utc"]]
    mat = pd.read_parquet(OUT / "_sim_matrix.parquet")
    mat = mat.rename(columns={"source": "source_bars"})
    m = mat[(mat.entry_mode == "first") & (mat.exit_strategy == "TIME3")].merge(feats, on="event_id")
    m["day"] = m.event_time_utc.dt.tz_convert(data.ET).dt.date
    rows = []
    for (src, sent), g in m.groupby(["source", "sentiment"]):
        b = cluster_boot(g.net_return.values, g.day.values)
        gb = cluster_boot(g.gross_return.values, g.day.values)
        rows.append({"cut": "sentiment (entry=first, exit=3-day close)", "source": src, "group": sent, "n": b["n"],
                     "mean_net": b["mean"], "net_ci_low": b["ci_low"], "net_ci_high": b["ci_high"], "mean_gross": gb["mean"],
                     "p_net_gt0": b["p_gt0"]})
    # subgroup scan (positive sentiment only): category x subcategory, Holm-corrected one-sided tests
    sub = m[m.sentiment == "positive"]
    scan = []
    for (src, cat, sc), g in sub.groupby(["source", "event_category", "event_subcategory"]):
        if len(g) >= 30:
            b = cluster_boot(g.net_return.values, g.day.values)
            scan.append({"cut": "positive subgroup scan", "source": src, "group": f"{cat}/{sc}", "n": b["n"], "mean_net": b["mean"],
                         "net_ci_low": b["ci_low"], "net_ci_high": b["ci_high"], "mean_gross": g.gross_return.mean(), "p_net_gt0": b["p_gt0"]})
    if scan:
        rej = holm([r["p_net_gt0"] for r in scan])
        for r, x in zip(scan, rej):
            r["survives_holm"] = x
    out = pd.DataFrame(rows + scan)
    out.to_csv(OUT / "_sentiment_signal.csv", index=False)
    print(out.round(4).to_string())


if __name__ == "__main__":
    main()
