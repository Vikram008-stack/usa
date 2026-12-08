"""Stage 0: stock universe (100 liquid US large caps, 11 GICS sectors) + benchmark ETFs.

NOTE: This list is analyst-curated from CURRENT large-cap leaders, not historical index
constituents (no point-in-time constituent source is available without a paid provider).
That introduces survivorship bias, which is reported in the data availability report.
"""
import pandas as pd

from .common import OUT

SECTORS = {
    "Technology": "AAPL MSFT NVDA AVGO ORCL CRM AMD ADBE CSCO QCOM INTC TXN",
    "Financial Services": "JPM BAC WFC GS MS V MA AXP BLK SCHW C",
    "Healthcare": "UNH JNJ LLY MRK ABBV PFE TMO ABT AMGN MDT ISRG",
    "Consumer Discretionary": "AMZN TSLA HD MCD NKE SBUX LOW BKNG TJX",
    "Consumer Staples": "WMT PG KO PEP COST PM MDLZ CL MO",
    "Industrials": "CAT GE HON UPS BA RTX LMT DE UNP ETN",
    "Energy": "XOM CVX COP SLB EOG OXY PSX MPC",
    "Communication Services": "GOOGL META NFLX DIS CMCSA T VZ TMUS",
    "Utilities": "NEE DUK SO D AEP EXC",
    "Materials": "LIN SHW APD FCX NEM ECL DOW",
    "Real Estate": "PLD AMT EQIX SPG O PSA CCI",
}
SECTOR_ETF = {
    "Technology": "XLK", "Financial Services": "XLF", "Healthcare": "XLV",
    "Consumer Discretionary": "XLY", "Consumer Staples": "XLP", "Industrials": "XLI",
    "Energy": "XLE", "Communication Services": "XLC", "Utilities": "XLU",
    "Materials": "XLB", "Real Estate": "XLRE",
}
BENCHMARKS = ["SPY", "QQQ", "IWM", "VIXY"]  # VIXY = VIX-futures ETF proxy; true VIX via FRED (key needed)


def build() -> pd.DataFrame:
    rows = [{"symbol": s, "sector": sec, "sector_etf": SECTOR_ETF[sec], "type": "stock"}
            for sec, syms in SECTORS.items() for s in syms.split()]
    df = pd.DataFrame(rows).drop_duplicates("symbol")
    etfs = pd.DataFrame(
        [{"symbol": e, "sector": "ETF", "sector_etf": e, "type": "sector_etf"} for e in SECTOR_ETF.values()]
        + [{"symbol": b, "sector": "ETF", "sector_etf": b, "type": "benchmark"} for b in BENCHMARKS])
    return pd.concat([df, etfs], ignore_index=True)


if __name__ == "__main__":
    u = build()
    u.to_csv(OUT / "01_stock_universe.csv", index=False)
    print(f"{(u.type == 'stock').sum()} stocks, {(u.type != 'stock').sum()} ETFs -> 01_stock_universe.csv")
