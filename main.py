import asyncio
import csv
from datetime import datetime, timezone

from engine import MicrostructureEngine
from feeds import SYMBOLS_CONFIG, binance_feed
from control import start_server, is_enabled, register_paper
from paper_executor import PaperExecutor


class Recorder:
    def __init__(self, path="signals.csv"):
        self.fh = open(path, "a", newline="")
        self.w = csv.writer(self.fh)
        if self.fh.tell() == 0:
            self.w.writerow([
                "ts_utc", "symbol", "side",
                "poc", "vah", "val", "extreme",
                "bar_close", "global_price",
                "z_score", "cur_lambda", "mean_lambda",
                "bar_duration_sec", "bar_arrival_rate", "bar_signed_vol",
            ])
            self.fh.flush()

    def log(self, s):
        self.w.writerow([
            datetime.now(timezone.utc).isoformat(),
            s["symbol"], s["side"],
            f"{s['poc']:.8f}", f"{s['vah']:.8f}", f"{s['val']:.8f}",
            f"{s['extreme']:.8f}",
            f"{s['bar_close']:.8f}", f"{s['global_price']:.8f}",
            f"{s['z_score']:.4f}",
            f"{s['cur_lambda']:.6e}", f"{s['mean_lambda']:.6e}",
            f"{s['bar_duration_sec']:.3f}",
            f"{s['bar_arrival_rate']:.3f}",
            f"{s['bar_signed_vol']:.6f}",
        ])
        self.fh.flush()

    def close(self):
        self.fh.close()


async def main():
    start_server()
    engines = {
        sym: MicrostructureEngine(
            sym, cfg["dollar_bar_threshold"], cfg["tick_bin_size"])
        for sym, cfg in SYMBOLS_CONFIG.items()
    }
    rec = Recorder("signals.csv")
    paper = PaperExecutor(starting_balance=1000.0)
    register_paper(paper)

    def on_signal(sig):
        rec.log(sig)
        print(f"[SIG] {sig['symbol']:>11} {sig['side']:<5} "
              f"ext={sig['extreme']:.6f} poc={sig['poc']:.6f} "
              f"z={sig['z_score']:.2f}")
        if is_enabled():
            paper.on_signal(sig)

    # Wire price checks into the feed loop via a wrapper
    # We monkey-patch the engine's process_tick to also feed the executor
    for sym, eng in engines.items():
        orig = eng.process_tick
        def make_wrapper(e, s):
            def wrapped(price, qty, is_buyer_maker, ts):
                # check paper exits on every tick
                paper.on_price(s, price)
                return e.process_tick(price, qty, is_buyer_maker, ts)
            return wrapped
        eng.process_tick = make_wrapper(eng, sym)

    tasks = [
        asyncio.create_task(binance_feed("spot",   engines, on_signal)),
        asyncio.create_task(binance_feed("linear", engines, on_signal)),
    ]
    try:
        await asyncio.gather(*tasks)
    finally:
        rec.close()
        paper.close()


if __name__ == "__main__":
    asyncio.run(main())
