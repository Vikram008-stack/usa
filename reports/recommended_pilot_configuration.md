# Recommended pilot configuration (Dec 14-18, 2026)

**Verdict: no configuration is statistically supported as profitable.** The evidence does not justify expecting profit.

## What the evidence supports
- The full engine as specified places 0 trades historically. Forcing 20+ trades would require disabling the positive-expected-return gate, which would be a rule the data does not support. Per the brief, safety rules override volume targets.
- Costs (modelled half-spread, tiered 2-8 bps/side, stops 2x) are small relative to the lack of gross edge.

## If a pilot is run anyway (operational test, not a profitability test)
- Paper trading only; all safety limits unchanged (10% stock, 25% sector, 0.2% risk/trade, 1% aggregate risk, 2% daily loss, 5% drawdown kill switch, 10 positions, $10M ADV, $5 price).
- Use the LIMITED tier ($2,500) or smaller so the test exercises order, reconciliation and exit plumbing at negligible risk.
- Entry/exit: first / C (defaults; the grid selected nothing). Treat the week as a data-collection exercise to extend the sample.
- Expect fewer than 20 trades. Do not relax gates to reach 20.

## What would change this recommendation
1. Longer news history (paid/other provider) to reach several hundred events per category.
2. Real historical quotes for spread/slippage (currently assumed).
3. Revenue/guidance consensus (not available free) to test Category A fully.
4. Re-running after Alpha Vantage fills all 98 symbols (about 3 more daily quotas).
