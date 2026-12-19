"""Paper trading executor — simulates fills against live prices, no orders."""
import time
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class PaperPosition:
    symbol: str
    side: str
    entry_price: float
    stop_loss: float
    take_profit: float
    qty: float
    notional: float
    entry_time: float


@dataclass
class PaperTrade:
    symbol: str
    side: str
    entry_price: float
    exit_price: float
    qty: float
    notional: float
    entry_time: float
    exit_time: float
    reason: str   # "TP", "SL", "END"
    gross_pnl: float
    fees: float
    net_pnl: float


class PaperExecutor:
    ROUND_TRIP_FEE_PCT = 0.0010
    RISK_PCT = 0.02
    SL_BUFFER_PCT = 0.0015
    MAX_OPEN = 1

    def __init__(self, starting_balance: float = 1000.0,
                 log_path: str = "paper_trades.csv"):
        self.balance = starting_balance
        self.starting_balance = starting_balance
        self.positions: Dict[str, PaperPosition] = {}
        self.trades: list = []
        self.log_path = log_path
        self._init_log()

    def _init_log(self):
        import csv, os
        new = not os.path.exists(self.log_path)
        self._fh = open(self.log_path, "a", newline="")
        self._w = csv.writer(self._fh)
        if new:
            self._w.writerow([
                "entry_time", "exit_time", "symbol", "side",
                "entry", "exit", "qty", "notional",
                "reason", "gross_pnl", "fees", "net_pnl",
                "balance_after",
            ])
            self._fh.flush()

    def on_signal(self, sig: dict):
        sym = sig["symbol"]
        if len(self.positions) >= self.MAX_OPEN:
            return None
        if sym in self.positions:
            return None

        side = sig["side"]
        entry = sig["global_price"]
        extreme = sig["extreme"]
        poc = sig["poc"]

        if side == "LONG":
            sl = extreme * (1.0 - self.SL_BUFFER_PCT)
            tp = poc
            risk = entry - sl
            reward = tp - entry
        else:
            sl = extreme * (1.0 + self.SL_BUFFER_PCT)
            tp = poc
            risk = sl - entry
            reward = entry - tp

        if risk <= 0 or reward <= 0:
            return None
        rr = reward / risk
        if rr < 1.5:
            return None

        risk_dollars = self.balance * self.RISK_PCT
        qty = risk_dollars / risk
        notional = qty * entry
        # Cap notional at 5x balance to prevent insane sizing
        if notional > self.balance * 5.0:
            notional = self.balance * 5.0
            qty = notional / entry

        pos = PaperPosition(
            symbol=sym, side=side, entry_price=entry,
            stop_loss=sl, take_profit=tp, qty=qty,
            notional=notional, entry_time=time.time(),
        )
        self.positions[sym] = pos
        print(f"[PAPER ENTRY] {sym} {side} @ {entry:.6f} | "
              f"TP={tp:.6f} SL={sl:.6f} | qty={qty:.6f} "
              f"notional=${notional:.2f} | R:R={rr:.2f}")
        return pos

    def on_price(self, sym: str, price: float):
        pos = self.positions.get(sym)
        if not pos:
            return None

        if pos.side == "LONG":
            hit_tp = price >= pos.take_profit
            hit_sl = price <= pos.stop_loss
        else:
            hit_tp = price <= pos.take_profit
            hit_sl = price >= pos.stop_loss

        if hit_tp:
            return self._close(pos, pos.take_profit, "TP")
        if hit_sl:
            return self._close(pos, pos.stop_loss, "SL")
        return None

    def _close(self, pos: PaperPosition, exit_price: float, reason: str):
        direction = 1.0 if pos.side == "LONG" else -1.0
        gross = direction * (exit_price - pos.entry_price) * pos.qty
        fees = pos.notional * self.ROUND_TRIP_FEE_PCT
        net = gross - fees
        self.balance += net

        t = PaperTrade(
            symbol=pos.symbol, side=pos.side,
            entry_price=pos.entry_price, exit_price=exit_price,
            qty=pos.qty, notional=pos.notional,
            entry_time=pos.entry_time, exit_time=time.time(),
            reason=reason, gross_pnl=gross, fees=fees, net_pnl=net,
        )
        self.trades.append(t)
        del self.positions[pos.symbol]

        from datetime import datetime, timezone
        self._w.writerow([
            datetime.fromtimestamp(t.entry_time, timezone.utc).isoformat(),
            datetime.fromtimestamp(t.exit_time, timezone.utc).isoformat(),
            t.symbol, t.side,
            f"{t.entry_price:.8f}", f"{t.exit_price:.8f}",
            f"{t.qty:.8f}", f"{t.notional:.4f}",
            t.reason, f"{t.gross_pnl:.4f}", f"{t.fees:.4f}",
            f"{t.net_pnl:.4f}", f"{self.balance:.4f}",
        ])
        self._fh.flush()

        print(f"[PAPER EXIT] {pos.symbol} {pos.side} {reason} @ {exit_price:.6f} | "
              f"net=${net:+.4f} | balance=${self.balance:.2f}")
        return t

    def stats(self) -> dict:
        if not self.trades:
            return {"n": 0, "win_rate": 0.0, "avg_net": 0.0,
                    "balance": self.balance,
                    "return_pct": (self.balance - self.starting_balance)
                                  / self.starting_balance * 100}
        wins = [t for t in self.trades if t.net_pnl > 0]
        return {
            "n": len(self.trades),
            "wins": len(wins),
            "win_rate": len(wins) / len(self.trades) * 100,
            "avg_net": sum(t.net_pnl for t in self.trades) / len(self.trades),
            "total_net": sum(t.net_pnl for t in self.trades),
            "balance": self.balance,
            "return_pct": (self.balance - self.starting_balance)
                          / self.starting_balance * 100,
        }

    def close(self):
        self._fh.close()
