# Adversarial Market-Making Agent — Yubi Engineering Challenge, Problem 3

An automated market maker that quotes two-sided markets profitably while defending itself against
adverse selection and toxic order flow. It comes with a deterministic, event-driven
limit-order-book simulator populated by hostile participants (latency snipers, informed traders,
spoofers, momentum chasers, a penny-jumping rival) and an evaluation harness that proves the
agent's invariants and benchmarks it against two baselines on unseen seeds and markets.

Write-up for reviewers: [SUBMISSION.md](SUBMISSION.md). Committed benchmark results:
[docs/results/](docs/results/) (`default/`, `oos/`, `stress/` each contain `report.md`, JSON and charts).

## Run it (one command)

```bash
make run          # docker build + in-sample & out-of-sample evaluation, < 3 min; reports in ./out
```

Without `make` (e.g. Windows PowerShell):

```powershell
docker build -t yubi-mm . ; docker run --rm -v "${PWD}/out:/app/out" yubi-mm
```

| Command | What it does |
|---|---|
| `make run` | 2 suites x 5 scenarios x 3 strategies x 3 seeds = 90 simulations (240 s simulated each), parallel; prints leaderboard + writes `out/<suite>/report.md`, `summary.json`, `results.json`, charts |
| `make test` | full automated suite inside the container: unit, property-based invariants (Hypothesis), adversarial scenarios, determinism/regression, benchmarks |
| `make bench` | the full benchmark behind `docs/results`: 6 seeds x 300 s, plus the extreme `stress` suite |
| `docker run --rm yubi-mm single --scenario stress --strategy full --seed 7 --strict` | one simulation, full metrics as JSON, aborts on the first invariant breach |

Local (no Docker, Python 3.11): `pip install --require-hashes --no-deps -r requirements.lock`, then
`PYTHONPATH=src python -m mm run ...` and `python -m pytest`.

## Architecture

```
               configs/*.yaml + seed ──▶ scenario builder (SeedSequence → independent streams)
                                                   │
┌──────────────────────────────── Simulation kernel (sim/engine.py) ─────────────────────────────────┐
│  min-heap of (timestamp_us, seq) events — deterministic tie-breaking                                │
│                                                                                                     │
│  FundamentalProcess ──private feed──▶ informed / sniper / LP            (regime-switching jumps)   │
│                                                                                                     │
│  Exchange (exchange/) ◀──orders (latency)── every participant ──reports (latency)──▶               │
│    price-time LOB · post-only · IOC · self-trade prevention · maker/taker fees · zero-sum clearing  │
│        │                                                                                            │
│        └──conflated L2 feed (per-subscriber latency) / book queries──▶ participants                 │
│                                                                                                     │
│  InvariantMonitor: after EVERY venue message, checks ground truth (exposure ceiling, no self-cross, │
│  cash/inventory conservation, book integrity)                                                       │
└─────────────────────────────────────────────────────────────────────────────────────────────────────┘
                                                   │ Strategy protocol: on_event(event) -> [actions]
                                                   ▼
┌──────────────────────────────────── Market-making agent (agent/) ──────────────────────────────────┐
│ features.py     ex-own, spoof-capped microprice · OFI · signed flow · EWMA σ · VPIN · jump detector │
│ fair_value.py   FV = microprice + βᵀx, β learned online by recursive least squares                   │
│ toxicity.py     per-side Bayesian P(toxic | own-fill markouts) ⊕ VPIN ⊕ directional flow ⊕ jumps    │
│ quoting.py      GLFT closed-form quotes; fill intensity λ(δ)=A·e^(−kδ) estimated online             │
│ market_maker.py widen / shade size / pull a side by toxicity → reconcile with resting orders        │
│ risk.py         worst-case exposure · msg-rate window · price band · kill switch → reduce-only      │
│ order_manager.py order state machine · fill de-dup · overfill guard · in-flight exposure            │
└─────────────────────────────────────────────────────────────────────────────────────────────────────┘
                                                   │
                                                   ▼
        analytics/: exact PnL attribution · markout curves · Sharpe · drawdown · latency
        report: bootstrap CIs, paired (common-random-number) comparisons, charts
```

### Execution flow of one agent decision

1. A `BookSnapshot` arrives (the book as of `md_latency` ago plus every trade print missed).
2. **Features**: our own resting orders are subtracted from the book. Outsized levels (more than
   3x typical depth, the spoofer's signature) are capped. Then microprice, OFI, flow, σ and VPIN
   are updated in O(1).
3. **Fair value**: microprice + learned drift. Samples mature after 1 s and update the RLS.
4. **Toxicity**: fills older than the markout horizon are graded, the Beta posteriors are
   updated, and the side scores and price widening are recomputed.
5. **Quotes**: GLFT half-spreads (inventory skew included) + per-side toxicity widening. Size is
   shaded by (1 − toxicity), and a side is pulled entirely above the threshold. Prices are
   rounded outward to ticks and clamped so they never cross the touch.
6. **Reconcile**: a resting order is kept (it holds queue priority) when its price is unchanged;
   otherwise it is cancelled and replaced. Cancels are sent before new orders.
7. **Risk gate**: every new order is shrunk or dropped so that position + all open orders on that
   side stays within ±max_position. The message-rate budget, price band and reduce-only mode are
   also enforced.

The same chain runs on fills (inventory changed), cancel acks (exposure freed) and a 100 ms
heartbeat, which also detects stale data.

### Strategies compared

| Mode | Fair value | Spread | Toxicity defence |
|---|---|---|---|
| `fixed` | mid | constant ±1 tick, no skew | none |
| `as` | ex-own microprice | GLFT with online A, k, σ, inventory skew | none |
| `full` | microprice + learned drift | GLFT + per-side adverse-selection widening | widen, shade size, pull side, jump burst |

All three share the exact same OMS, risk gate and invariant monitor. Only the decision logic differs.

## Repository layout

```
├── README.md · SUBMISSION.md · Dockerfile · Makefile · pyproject.toml · requirements.lock
├── configs/        default.yaml (in-sample) · oos.yaml (unseen seeds + perturbed market) · stress.yaml
├── docs/results/   committed benchmark reports (markdown, JSON, PNG)
├── src/mm/
│   ├── core/       integer-unit domain types (ticks, lots, milli-tick cash)
│   ├── exchange/   order_book.py · exchange.py (matching + clearing)
│   ├── sim/        engine.py · price_process.py · scenario.py (+ InvariantMonitor) · traders/
│   ├── agent/      features · fair_value · toxicity · quoting · risk · order_manager · market_maker · baselines
│   ├── gateway/    interface.py — the Strategy protocol (venue-agnostic seam for the tournament)
│   ├── analytics/  pnl.py (attribution, markouts) · metrics.py · report.py
│   ├── runner.py   parallel suite execution + determinism digest
│   └── cli.py      `python -m mm run | single`
└── tests/          unit/ · invariants/ · adversarial/ · regression/ · benchmarks/
```

## Reproducibility

- Base image pinned by digest. Every dependency pinned by version and SHA-256
  (`pip install --require-hashes --no-deps`).
- All randomness comes from seeded `numpy.random.SeedSequence` streams, and the event heap breaks
  ties by sequence number. Each report prints a determinism digest (a SHA-256 over all
  non-wall-clock results), and a test asserts that serial and parallel runs produce identical digests.
- All money is integer (milli-ticks), so zero-sum conservation is checked exactly rather than
  within a tolerance.

## Plugging into the live tournament

The agent only implements `on_start(ts)` / `on_event(event) -> list[action]`
([gateway/interface.py](src/mm/gateway/interface.py)). It never reads simulator state. A tournament
adapter needs to translate the venue's market data and execution reports into these events and
our actions into venue orders. That adapter is the only new code needed.
