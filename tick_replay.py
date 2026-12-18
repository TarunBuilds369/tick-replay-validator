#!/usr/bin/env python3
"""Tick-replay validator for funded-account drawdown rules.

Replays a tick stream against a fill log, re-computes account equity
tick by tick (realized + unrealized), and verifies whether a trailing
drawdown or daily-loss breach was legitimate. Built to rehearse
prop-firm dispute-resolution workflows.

Exit codes: 0 = PASS, 2 = BREACH, 1 = input error.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path


def parse_ts(s: str) -> datetime:
    # Accept ISO-8601 with trailing Z (Python 3.10 fromisoformat needs +00:00).
    return datetime.fromisoformat(s.strip().replace("Z", "+00:00"))


def load_ticks(path: str):
    with open(path, newline="") as f:
        return [(parse_ts(r["timestamp"]), r["symbol"].upper(), float(r["price"]))
                for r in csv.DictReader(f)]


def load_fills(path: str):
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            side, qty = r["side"].upper(), int(r["qty"])
            if side not in ("BUY", "SELL"):
                raise ValueError(f"bad side '{side}' in fills")
            if qty <= 0:
                raise ValueError("fill qty must be positive")
            rows.append((parse_ts(r["timestamp"]), r["symbol"].upper(),
                         side, qty, float(r["price"])))
    return rows


class RuleEngine:
    """Average-cost position accounting + intraday trailing drawdown."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.balance = float(cfg["starting_balance"])
        self.realized = 0.0
        self.positions: dict[str, list] = {}   # symbol -> [signed qty, avg price]
        self.last_price: dict[str, float] = {}
        self.peak = self.balance
        self.peak_ts = None
        self.day = None
        self.day_start_equity = self.balance
        self.breach = None

    def point_value(self, sym: str) -> float:
        if sym not in self.cfg["point_values"]:
            raise ValueError(f"no point_value configured for {sym}")
        return float(self.cfg["point_values"][sym])

    def apply_fill(self, sym: str, side: str, qty: int, price: float):
        pv = self.point_value(sym)
        self.realized -= self.cfg.get("commission_per_side", 0.0) * qty
        pos = self.positions.setdefault(sym, [0, 0.0])
        signed = qty if side == "BUY" else -qty

        if pos[0] == 0 or (pos[0] > 0) == (signed > 0):
            # Opening or adding: recompute weighted average entry.
            total = abs(pos[0]) + qty
            pos[1] = (pos[1] * abs(pos[0]) + price * qty) / total
            pos[0] += signed
        else:
            # Reducing / closing / flipping.
            closed = min(qty, abs(pos[0]))
            direction = 1 if pos[0] > 0 else -1
            self.realized += (price - pos[1]) * closed * pv * direction
            pos[0] += signed
            if pos[0] == 0:
                pos[1] = 0.0
            elif (pos[0] > 0) != (direction > 0):
                pos[1] = price  # flipped: remainder opens at fill price
        self.last_price.setdefault(sym, price)

    def equity(self) -> float:
        unrealized = 0.0
        for sym, (qty, avg) in self.positions.items():
            if qty:
                mark = self.last_price.get(sym, avg)
                unrealized += (mark - avg) * qty * self.point_value(sym)
        return self.balance + self.realized + unrealized

    def on_event(self, kind: str, ts: datetime, payload) -> float:
        if kind == "tick":
            sym, price = payload
            self.last_price[sym] = price
            trigger = f"tick {sym} {price:.2f}"
        else:
            sym, side, qty, price = payload
            self.apply_fill(sym, side, qty, price)
            trigger = f"fill {sym} {side} {qty} @ {price:.2f}"

        eq = self.equity()
        if eq > self.peak:
            self.peak, self.peak_ts = eq, ts

        dd = float(self.cfg["trailing_max_drawdown"])
        limit = float(self.cfg["daily_loss_limit"])
        rule = None
        if eq <= self.peak - dd:            # touch = breach
            rule, threshold = "TRAILING_DRAWDOWN", self.peak - dd
        elif eq - self.day_start_equity <= -limit:
            rule, threshold = "DAILY_LOSS_LIMIT", self.day_start_equity - limit

        if rule:
            self.breach = {
                "rule": rule,
                "timestamp": ts.isoformat(),
                "trigger": trigger,
                "equity": round(eq, 2),
                "threshold": round(threshold, 2),
                "peak_equity": round(self.peak, 2),
                "day_start_equity": round(self.day_start_equity, 2),
                "daily_pnl": round(eq - self.day_start_equity, 2),
                "open_positions": {s: {"qty": q, "avg_price": a}
                                   for s, (q, a) in self.positions.items() if q},
            }
        return eq


def replay(cfg, ticks, fills, trace_path=None):
    # Merge into one ordered stream. Fills apply BEFORE ticks at equal
    # timestamps so a fill is never marked by a stale prior tick.
    events = [(ts, 1, "tick", (sym, px)) for ts, sym, px in ticks]
    events += [(ts, 0, "fill", (sym, side, qty, px))
               for ts, sym, side, qty, px in fills]
    events.sort(key=lambda e: (e[0], e[1]))

    eng = RuleEngine(cfg)
    n_ticks = n_fills = 0
    eq = eng.equity()
    first_ts = last_ts = events[0][0]

    trace_f = trace_w = None
    if trace_path:
        trace_f = open(trace_path, "w", newline="")
        trace_w = csv.writer(trace_f)
        trace_w.writerow(["timestamp", "equity", "peak", "threshold", "daily_pnl"])

    for ts, _, kind, payload in events:
        if eng.day != ts.date():            # day rollover: anchor BEFORE event
            eng.day = ts.date()
            eng.day_start_equity = eng.equity()
        eq = eng.on_event(kind, ts, payload)
        last_ts = ts
        if kind == "tick":
            n_ticks += 1
        else:
            n_fills += 1
        if trace_w:
            trace_w.writerow([ts.isoformat(), f"{eq:.2f}", f"{eng.peak:.2f}",
                              f"{eng.peak - cfg['trailing_max_drawdown']:.2f}",
                              f"{eq - eng.day_start_equity:.2f}"])
        if eng.breach:                      # real rule engines halt at breach
            break

    if trace_f:
        trace_f.close()

    return {
        "verdict": "BREACH" if eng.breach else "PASS",
        "breach": eng.breach,
        "stats": {
            "ticks_processed": n_ticks,
            "fills_processed": n_fills,
            "window_start": first_ts.isoformat(),
            "window_end": last_ts.isoformat(),
            "final_equity": round(eq, 2),
            "peak_equity": round(eng.peak, 2),
            "peak_ts": eng.peak_ts.isoformat() if eng.peak_ts else None,
            "realized_pnl": round(eng.realized, 2),
            "unrealized_pnl": round(eq - eng.balance - eng.realized, 2),
            "open_positions": {s: {"qty": q, "avg_price": a}
                               for s, (q, a) in eng.positions.items() if q},
        },
        "config": cfg,
    }


def usd(x): return f"${x:,.2f}"


def print_summary(r):
    c, s = r["config"], r["stats"]
    print("Tick-Replay Validator — funded account rule check")
    print(f"Account {usd(c['starting_balance'])} | trailing DD "
          f"{usd(c['trailing_max_drawdown'])} | daily loss limit "
          f"{usd(c['daily_loss_limit'])}")
    print(f"Replayed {s['ticks_processed']} ticks / {s['fills_processed']} fills "
          f"({s['window_start']} -> {s['window_end']})")
    print(f"\nPeak equity : {usd(s['peak_equity'])} @ {s['peak_ts']}")
    if r["breach"]:
        b = r["breach"]
        print(f"\nBreach      : {b['rule']}")
        print(f"  at        : {b['timestamp']}  ({b['trigger']})")
        print(f"  equity    : {usd(b['equity'])}")
        print(f"  threshold : {usd(b['threshold'])}")
        print(f"  open      : {b['open_positions']}")
        print(f"\nVERDICT: BREACH — {b['rule']} (replay halted)")
    else:
        print(f"Final equity: {usd(s['final_equity'])} "
              f"(realized {usd(s['realized_pnl'])}, "
              f"unrealized {usd(s['unrealized_pnl'])})")
        print("\nVERDICT: PASS — no rule violated")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ticks", required=True)
    ap.add_argument("--fills", required=True)
    ap.add_argument("--account", default="account.json")
    ap.add_argument("--json", help="write full report as JSON")
    ap.add_argument("--trace", help="write per-event equity curve CSV")
    args = ap.parse_args(argv)
    try:
        cfg = json.loads(Path(args.account).read_text())
        ticks, fills = load_ticks(args.ticks), load_fills(args.fills)
        if not ticks:
            raise ValueError("ticks file is empty")
        report = replay(cfg, ticks, fills, trace_path=args.trace)
    except (OSError, ValueError, KeyError) as e:
        print(f"input error: {e}", file=sys.stderr)
        return 1
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2))
    print_summary(report)
    return 2 if report["verdict"] == "BREACH" else 0


if __name__ == "__main__":
    sys.exit(main())