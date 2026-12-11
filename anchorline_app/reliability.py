"""News-source reliability learned from CLOSED pilot paper trades.

Documented rule (strategy choice, not an assignment rule): every source starts at weight 1.00. When a pilot paper trade driven by that source closes,
its realised result after costs moves the weight by +0.05 (gain), -0.05 (loss) or 0 (flat), clamped to [0.50, 1.50]. Each closed trade is applied exactly
once. The weight is RECORDED with a full audit trail (before, after, outcome, rule); it does not yet scale stage-1 scores, because changing scoring
weights needs validation evidence that two or three trades cannot give. Shadow simulation and controlled tests never move a weight."""
STEP, LO, HI, START = 0.05, 0.50, 1.50, 1.00
RULE = "gain +0.05 / loss -0.05 / flat 0; clamp 0.50-1.50; one update per closed pilot paper trade"


def next_weight(old: float, pnl: float) -> float:
    if pnl is None or pnl == 0:
        return old
    return round(min(HI, max(LO, old + (STEP if pnl > 0 else -STEP))), 4)


def apply_closed(c) -> list:
    """PostgreSQL connection. Applies every closed strategy_paper position not yet in the log; returns the audit rows written."""
    done = {r[0] for r in c.execute("SELECT event_id FROM public.source_reliability_log").fetchall()}
    out = []
    rows = c.execute("SELECT p.event_id, p.pnl, n.source FROM positions p JOIN news_events n ON n.event_id=p.event_id WHERE p.kind='strategy_paper' AND p.status='closed' ORDER BY p.exit_time").fetchall()
    for ev, pnl, src in rows:
        if ev in done or src is None:
            continue
        r = c.execute("SELECT weight FROM public.source_reliability WHERE source=%s", (src,)).fetchone()
        old = r[0] if r else START
        new = next_weight(old, pnl)
        c.execute("INSERT INTO public.source_reliability(source,weight,closed_trades) VALUES(%s,%s,1) ON CONFLICT(source) DO UPDATE SET weight=EXCLUDED.weight, closed_trades=public.source_reliability.closed_trades+1, updated_at=now()", (src, new))
        c.execute("INSERT INTO public.source_reliability_log(source,event_id,pnl,outcome,weight_before,weight_after,rule) VALUES(%s,%s,%s,%s,%s,%s,%s)",
                  (src, ev, pnl, "gain" if pnl > 0 else "loss" if pnl < 0 else "flat", old, new, RULE))
        out.append({"source": src, "event_id": ev, "before": old, "after": new})
    return out
