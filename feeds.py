import asyncio
import json
import websockets

SYMBOLS_CONFIG = {
    "BTC/USDT":   {"feed_type": "spot",   "binance": "btcusdt",
                   "bybit": "BTCUSDT",   "dollar_bar_threshold": 12_000_000.0,
                   "tick_bin_size": 25.0},
    "ETH/USDT":   {"feed_type": "spot",   "binance": "ethusdt",
                   "bybit": "ETHUSDT",   "dollar_bar_threshold": 5_000_000.0,
                   "tick_bin_size": 1.5},
    "XRP/USDT":   {"feed_type": "spot",   "binance": "xrpusdt",
                   "bybit": "XRPUSDT",   "dollar_bar_threshold": 1_500_000.0,
                   "tick_bin_size": 0.0015},
    "DOGE/USDT":  {"feed_type": "spot",   "binance": "dogeusdt",
                   "bybit": "DOGEUSDT",  "dollar_bar_threshold": 1_000_000.0,
                   "tick_bin_size": 0.0004},
    "BNB/USDT":   {"feed_type": "spot",   "binance": "bnbusdt",
                   "bybit": "BNBUSDT",   "dollar_bar_threshold": 1_000_000.0,
                   "tick_bin_size": 0.50},
    "GOLD/USDT":  {"feed_type": "spot",   "binance": "paxgusdt",
                   "bybit": "XAUTUSDT",  "dollar_bar_threshold": 600_000.0,
                   "tick_bin_size": 2.0},
    "SILVER/USDT":{"feed_type": "linear", "binance": "xagusdt",
                   "bybit": "XAGUSDT",   "dollar_bar_threshold": 400_000.0,
                   "tick_bin_size": 0.05},
}


async def binance_feed(feed_type, engines, on_signal):
    subset = {c["binance"]: s for s, c in SYMBOLS_CONFIG.items()
              if c["feed_type"] == feed_type}
    if not subset:
        return
    base = ("wss://stream.binance.com:9443" if feed_type == "spot"
            else "wss://fstream.binance.com")
    streams = "/".join(f"{b}@aggTrade" for b in subset)
    url = f"{base}/stream?streams={streams}"
    while True:
        try:
            async with websockets.connect(url, ping_interval=20) as ws:
                print(f"[Feed] binance {feed_type}: {list(subset.values())}")
                async for raw in ws:
                    d = json.loads(raw).get("data", {})
                    k = d.get("s", "").lower()
                    if k in subset:
                        sym = subset[k]
                        sig = engines[sym].process_tick(
                            float(d["p"]), float(d["q"]),
                            bool(d["m"]), float(d["T"]) / 1000.0)
                        if sig:
                            on_signal(sig)
        except Exception as e:
            print(f"[Feed] binance {feed_type} reconnecting: {e}")
            await asyncio.sleep(3)


async def bybit_feed(feed_type, engines, on_signal):
    subset = {c["bybit"]: s for s, c in SYMBOLS_CONFIG.items()
              if c["feed_type"] == feed_type}
    if not subset:
        return
    url = ("wss://stream.bybit.com/v5/public/spot" if feed_type == "spot"
           else "wss://stream.bybit.com/v5/public/linear")
    args = [f"publicTrade.{b}" for b in subset]
    while True:
        try:
            async with websockets.connect(url, ping_interval=20) as ws:
                await ws.send(json.dumps({"op": "subscribe", "args": args}))
                print(f"[Feed] bybit {feed_type}: {list(subset.values())}")
                async for raw in ws:
                    msg = json.loads(raw)
                    if msg.get("topic", "").startswith("publicTrade."):
                        for t in msg["data"]:
                            if t["s"] in subset:
                                sym = subset[t["s"]]
                                sig = engines[sym].process_tick(
                                    float(t["p"]), float(t["v"]),
                                    (t["S"] == "Sell"), float(t["T"]) / 1000.0)
                                if sig:
                                    on_signal(sig)
        except Exception as e:
            print(f"[Feed] bybit {feed_type} reconnecting: {e}")
            await asyncio.sleep(3)
