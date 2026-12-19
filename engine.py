from collections import deque, defaultdict
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple
import math

ROLLING_BARS_WINDOW = 50
LAMBDA_WINDOW = 20
Z_SCORE_THRESHOLD = 2.5
LAMBDA_COLLAPSE_RATIO = 0.50
POC_MAX_SHIFT_BINS = 2
ARRIVAL_RATE_DECAY_RATIO = 0.7
VERBOSE_BARS = True


@dataclass
class DollarBar:
    open_price: float
    high_price: float
    low_price: float
    close_price: float
    total_volume: float
    dollar_volume: float
    signed_volume: float
    trade_count: int
    duration_sec: float
    bin_volumes: Dict[int, float] = field(default_factory=dict)

    @property
    def delta_price(self) -> float:
        return self.close_price - self.open_price

    @property
    def arrival_rate(self) -> float:
        return self.trade_count / max(self.duration_sec, 0.001)


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _std(xs):
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _cov(xs, ys):
    n = len(xs)
    if n < 2:
        return 0.0
    mx, my = _mean(xs), _mean(ys)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (n - 1)


def _var(xs):
    return _cov(xs, xs)


class MicrostructureEngine:
    def __init__(self, symbol: str, dollar_threshold: float, bin_size: float):
        self.symbol = symbol
        self.dollar_threshold = dollar_threshold
        self.bin_size = bin_size
        self.bars: deque = deque(maxlen=ROLLING_BARS_WINDOW)
        self.poc_history: deque = deque(maxlen=5)
        self.latest_global_price: float = 0.0
        self._reset_accumulator()
        self.pending_signal: Optional[str] = None
        self.pending_extreme_price: float = 0.0
        self.pending_arrival_rate: float = 0.0
        self.pending_z: float = 0.0
        self.pending_cur_lambda: float = 0.0
        self.pending_mean_lambda: float = 0.0
        self.pending_bar_close: float = 0.0
        self.pending_bar_duration: float = 0.0

    def _reset_accumulator(self):
        self.cur_open = None
        self.cur_high = -1e18
        self.cur_low = 1e18
        self.cur_vol = 0.0
        self.cur_dollar_vol = 0.0
        self.cur_signed_vol = 0.0
        self.cur_trades = 0
        self.cur_start_time = None
        self.cur_bins: Dict[int, float] = defaultdict(float)

    def _bin_idx(self, price: float) -> int:
        return int(round(price / self.bin_size))

    def _bin_price(self, idx: int) -> float:
        return idx * self.bin_size

    def process_tick(self, price, qty, is_buyer_maker, ts) -> Optional[dict]:
        self.latest_global_price = price
        dollar_val = price * qty
        sign = -1.0 if is_buyer_maker else 1.0

        if self.cur_open is None:
            self.cur_open = price
            self.cur_start_time = ts

        self.cur_high = max(self.cur_high, price)
        self.cur_low = min(self.cur_low, price)
        self.cur_vol += qty
        self.cur_dollar_vol += dollar_val
        self.cur_signed_vol += sign * qty
        self.cur_trades += 1
        self.cur_bins[self._bin_idx(price)] += qty

        if self.cur_dollar_vol >= self.dollar_threshold:
            bar = DollarBar(
                open_price=self.cur_open,
                high_price=self.cur_high,
                low_price=self.cur_low,
                close_price=price,
                total_volume=self.cur_vol,
                dollar_volume=self.cur_dollar_vol,
                signed_volume=self.cur_signed_vol,
                trade_count=self.cur_trades,
                duration_sec=max(ts - self.cur_start_time, 0.001),
                bin_volumes=dict(self.cur_bins),
            )
            self._reset_accumulator()
            return self._on_bar_closed(bar)
        return None

    def _compute_poc_and_va(self) -> Tuple[float, float, float]:
        total_bins: Dict[int, float] = defaultdict(float)
        total_vol = 0.0
        for b in self.bars:
            for idx, vol in b.bin_volumes.items():
                total_bins[idx] += vol
                total_vol += vol

        if not total_bins:
            return 0.0, 0.0, 0.0

        poc_idx = max(total_bins.items(), key=lambda kv: kv[1])[0]
        ranked = sorted(total_bins.items(), key=lambda kv: kv[1], reverse=True)
        cum = 0.0
        picked = []
        target = total_vol * 0.682
        for idx, vol in ranked:
            cum += vol
            picked.append(idx)
            if cum >= target:
                break
        vah = self._bin_price(max(picked))
        val = self._bin_price(min(picked))
        poc = self._bin_price(poc_idx)
        return poc, vah, val

    def _kyles_lambda_and_z(self):
        recent = list(self.bars)[-LAMBDA_WINDOW:]
        dp = [b.delta_price for b in recent]
        sv = [b.signed_volume for b in recent]

        abs_sv = [abs(x) for x in sv]
        if len(abs_sv) < 2:
            return 0.0, 0.0, 0.0
        z = (abs_sv[-1] - _mean(abs_sv[:-1])) / (_std(abs_sv[:-1]) + 1e-12)

        lam = []
        for i in range(5, len(dp) - 1):
            sdp, ssv = dp[i - 5:i], sv[i - 5:i]
            v = _var(ssv)
            if v > 1e-12:
                lam.append(abs(_cov(sdp, ssv) / v))

        if len(lam) < 2:
            return 0.0, 0.0, z
        return lam[-1], _mean(lam[:-1]), z

    def _on_bar_closed(self, bar: DollarBar) -> Optional[dict]:
        self.bars.append(bar)

        if VERBOSE_BARS:
            print(f"[{self.symbol}] bar {bar.duration_sec:7.1f}s  "
                  f"vol=${bar.dollar_volume:,.0f}  trades={bar.trade_count}  "
                  f"close={bar.close_price:.6f}")

        if len(self.bars) < LAMBDA_WINDOW:
            if len(self.bars) % 5 == 0:
                print(f"[{self.symbol}] warmup {len(self.bars)}/{LAMBDA_WINDOW}")
            return None

        poc, vah, val = self._compute_poc_and_va()
        self.poc_history.append(poc)
        if len(self.poc_history) < 5:
            return None

        cur_lam, mean_lam, z = self._kyles_lambda_and_z()

        drift_bins = abs(max(self.poc_history) - min(self.poc_history)) / self.bin_size
        poc_flat = drift_bins <= POC_MAX_SHIFT_BINS

        ctx = dict(
            symbol=self.symbol, poc=poc, vah=vah, val=val,
            z_score=z, cur_lambda=cur_lam, mean_lambda=mean_lam,
            bar_close=bar.close_price, global_price=self.latest_global_price,
            bar_duration_sec=bar.duration_sec,
            bar_arrival_rate=bar.arrival_rate,
            bar_signed_vol=bar.signed_volume,
        )

        if self.pending_signal and poc_flat:
            decayed = (bar.arrival_rate
                       < ARRIVAL_RATE_DECAY_RATIO * self.pending_arrival_rate)
            spike_ctx = {**ctx,
                         "z_score": self.pending_z,
                         "cur_lambda": self.pending_cur_lambda,
                         "mean_lambda": self.pending_mean_lambda,
                         "bar_close": self.pending_bar_close,
                         "bar_duration_sec": self.pending_bar_duration}
            if (self.pending_signal == "SHORT"
                    and bar.signed_volume < 0 and decayed):
                self.pending_signal = None
                return {**spike_ctx, "side": "SHORT",
                        "extreme": self.pending_extreme_price}
            if (self.pending_signal == "LONG"
                    and bar.signed_volume > 0 and decayed):
                self.pending_signal = None
                return {**spike_ctx, "side": "LONG",
                        "extreme": self.pending_extreme_price}

        self.pending_signal = None

        collapsed = (mean_lam > 0) and (cur_lam < LAMBDA_COLLAPSE_RATIO * mean_lam)
        if poc_flat and z >= Z_SCORE_THRESHOLD and collapsed:
            if bar.close_price > vah and bar.signed_volume > 0:
                self.pending_signal = "SHORT"
                self.pending_extreme_price = bar.high_price
                self.pending_arrival_rate = bar.arrival_rate
                self.pending_z = z
                self.pending_cur_lambda = cur_lam
                self.pending_mean_lambda = mean_lam
                self.pending_bar_close = bar.close_price
                self.pending_bar_duration = bar.duration_sec
                print(f"[{self.symbol}] spike>VAH z={z:.2f} -> await k+1")
            elif bar.close_price < val and bar.signed_volume < 0:
                self.pending_signal = "LONG"
                self.pending_extreme_price = bar.low_price
                self.pending_arrival_rate = bar.arrival_rate
                self.pending_z = z
                self.pending_cur_lambda = cur_lam
                self.pending_mean_lambda = mean_lam
                self.pending_bar_close = bar.close_price
                self.pending_bar_duration = bar.duration_sec
                print(f"[{self.symbol}] spike<VAL z={z:.2f} -> await k+1")
        return None
