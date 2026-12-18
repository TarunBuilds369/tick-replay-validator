# tick-replay-validator

Replays a tick stream against a trader's fill log and re-derives funded-account
equity tick by tick to verify whether a **trailing drawdown** or **daily loss**
breach was legitimate. Built to rehearse prop-firm dispute workflows: when a
trader says "your drawdown math is wrong," this reproduces the breach (or
clears the account) from raw data.

Python 3.10+, standard library only.

## Quickstart

```bash
python tools/make_samples.py
python tick_replay.py --ticks samples/ticks_breach.csv --fills samples/fills_breach.csv --json report.json
python tick_replay.py --ticks samples/ticks_clean.csv  --fills samples/fills_clean.csv
```

## Sample output

![sample output](docs/sample-output.png)

## Rule semantics

- **Intraday trailing drawdown** on total equity (realized + unrealized). Peak
  ratchets up only; threshold = peak − drawdown. Touching the threshold = breach.
- **Daily loss limit** measured from equity at the first event of each UTC day.
- Replay **halts at the first breach**, mirroring how rule engines disable accounts.
- Fills apply **before** ticks at identical timestamps (deterministic ordering).
- Average-cost accounting; supports adds, closes, and position flips; per-side
  commission; per-symbol point values (NQ/MNQ/ES/MES/YM).

## Input formats

`ticks.csv`: `timestamp,symbol,price` — ISO-8601 UTC, e.g. `2026-12-14T14:30:10.250Z`
`fills.csv`: `timestamp,symbol,side,qty,price` — side = BUY|SELL

`account.json`: starting balance, trailing drawdown, daily loss limit,
commission per side, point values per symbol.

## Outputs

- Console verdict summary; exit codes: `0` PASS, `2` BREACH, `1` input error
- `--json report.json`: full machine-readable report (attachable to a ticket)
- `--trace equity.csv`: per-event equity/peak/threshold curve

## Limitations (deliberate)

- Day boundary is UTC calendar date, not the CME exchange session.
- Plain trailing drawdown — no EOD-trailing or lock-at-threshold variants.
- Floats for money (fine for validation; use Decimal for ledger-grade work).
- Synthetic sample data; not affiliated with any prop firm's actual engine.