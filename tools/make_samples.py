#!/usr/bin/env python3
"""Deterministic synthetic tick/fill data (seeded — same output everywhere).

Two scenarios on NQ (with ES ticks alongside to exercise multi-symbol
marking): trader buys 2 NQ @ 21500, price rallies +60 pts, then reverses.
  breach: reversal to 21488 -> trailing drawdown violated
  clean : reversal only to 21522 -> PASS
"""
import csv
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEED = 42
START = datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc)  # 09:30 ET open
OUT = Path(__file__).resolve().parent.parent / "samples"


def path_value(anchors, t):
    for (t0, v0), (t1, v1) in zip(anchors, anchors[1:]):
        if t0 <= t <= t1:
            return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return anchors[-1][1]


def iso(dt):
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def write_scenario(name, anchors):
    rng = random.Random(SEED)
    tick_rows = []
    for i in range(721):                       # 180 s at 250 ms
        t = i * 0.25
        ts = iso(START + timedelta(seconds=t))
        nq = path_value(anchors, t) + rng.uniform(-0.25, 0.25)
        es = 6050 + rng.uniform(-1.5, 1.5)
        tick_rows.append([ts, "NQ", f"{round(nq * 4) / 4:.2f}"])   # 0.25 tick
        tick_rows.append([ts, "ES", f"{round(es * 4) / 4:.2f}"])
    with open(OUT / f"ticks_{name}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "symbol", "price"])
        w.writerows(tick_rows)
    with open(OUT / f"fills_{name}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "symbol", "side", "qty", "price"])
        w.writerow([iso(START + timedelta(seconds=10)), "NQ", "BUY", 2, "21500.00"])
    print(f"wrote samples/ticks_{name}.csv ({len(tick_rows)} ticks) + fills_{name}.csv")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    write_scenario("breach", [(0, 21500), (10, 21500), (70, 21560), (160, 21488), (180, 21488)])
    write_scenario("clean",  [(0, 21500), (10, 21500), (70, 21560), (160, 21522), (180, 21522)])