# Demo: fetch Tencent 1m data via yfinance and output JSON lines
# Usage: python fetch_tencent.py [symbol] [period] [interval]
import sys
import json
import yfinance as yf

symbol = sys.argv[1] if len(sys.argv) > 1 else "0700.HK"
period = sys.argv[2] if len(sys.argv) > 2 else "7d"
interval = sys.argv[3] if len(sys.argv) > 3 else "1m"

ticker = yf.Ticker(symbol)
df = ticker.history(period=period, interval=interval)

for ts, row in df.iterrows():
    print(json.dumps({
        "time": str(ts),
        "open": round(float(row["Open"]), 5),
        "high": round(float(row["High"]), 5),
        "low": round(float(row["Low"]), 5),
        "close": round(float(row["Close"]), 5),
        "volume": round(float(row["Volume"]), 5),
    }))
    sys.stdout.flush()
