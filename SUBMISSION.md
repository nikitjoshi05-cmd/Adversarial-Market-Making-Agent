**Submission Header:** Problem 3 – Adversarial Market-Making Agent
**Candidate Name:** Nikit Joshi
**Institution & Roll Identifier:** Vellore Institute of Technology, Chennai | 23BRS1042
**GitHub Repository Link:** https://github.com/nikitjoshi05-cmd/Adversarial-Market-Making-Agent
**Target Commit Hash:** b38c9be22b125f19bc1c3e000f819ecf18a13f70

## 1. Problem Definition
A market maker earns the spread from uninformed flow but loses to traders who know more
(informed) or move faster (snipers). Goal: quote profitably, detect and price toxicity, never
breach hard risk limits, and generalise to unseen markets and opponents.

## 2. Solution Approach
1. `make run` simulates 90 markets: 5 adversarial scenarios, in-sample and out-of-sample.
2. Hostile traders: sniper, informed, spoofer, momentum, rival maker, slow LP. The agent and two
   baselines face identical random streams.
3. Output: a leaderboard with CIs, paired win rates, PnL attribution and markouts.

**Trade-off:** the agent buys safety with volume: wider, smaller quotes on toxic flow mean
fewer fills, much smaller tail losses.

## 3. User Interface
A CLI leaderboard plus Markdown, JSON and PNG reports (`docs/results/`); `mm single --strict`
replays any seed, aborting on the first invariant breach.

## 4. System Architecture & Technical Approach
- **Simulator:** a deterministic event heap; a price-time LOB with post-only, IOC and STP;
  per-participant latency; a regime-switching jump-diffusion fundamental.
- **Fair value:** microprice on the ex-own book, levels above 3× typical depth capped
  (anti-spoofing). Plus a drift βᵀ[OFI, flow, imbalance], with β learned online by
  recursive least squares starting from 0.
- **Toxicity:** a per-side Beta posterior that a fill is toxic, graded by 1 s markouts and
  combined with VPIN, directional flow and a jump detector. Only toxicity above the prior counts.
- **Quoting:** GLFT. δ = (1/γ)ln(1+γ/k) ± skew(q)·σ, plus toxicity × expected adverse move.
  A and k are fitted online from our own fills. Toxicity also shades size or pulls a side.
- **Data structures:** FIFO deques per price level, bisect-sorted prices, integer cash.

## 5. Invariants, Concurrency & Edge Conditions
Checked against venue truth after every message, plus Hypothesis property tests:
- position + all open orders per side (in-flight included) ≤ max_position;
- zero-sum cash and inventory; no overfill or double fill; the ledger reconciles with the venue;
- legal order-state transitions; the rate limit holds in every 1 s window;
- the PnL identity holds; the kill switch latches; parallel runs match serial runs.

Edge tests: crash, sniper swarm, spoofing, stale feed, empty or one-sided book, order races,
duplicate fills.

## 6. Empirical Benchmarks (`docs/results`)
Mean over 6 seeds × 5 scenarios × 300 s; PnL in ticks·lots with 95% bootstrap CIs.

| Suite | Fixed | Avellaneda–Stoikov | Full agent |
|---|---|---|---|
| Out-of-sample PnL | −427 [−785,−65] | 375 [109,626] | **707 [518,881]** |
| OOS Sharpe(1h) / maxDD | −0.9 / 1333 | 14.8 / 358 | **20.0 / 165** |
| In-sample PnL / maxDD | 162 / 842 | 58 / 335 | **317 / 127** |
| Stress PnL / maxDD | −945 / 1721 | −1062 / 1197 | **−206 / 558** |

- **OOS:** beats AS in all 5 scenarios (83–100% paired wins).
- **Losses (in-sample):** *toxic*, −48 [−94,−4] vs AS: widening forfeited 115 spread capture to
  save 72 inventory loss. *Spoofing*, −625 [−948,−238] vs fixed: ~1.9× our volume, but 11× our
  inventory and 7× our drawdown. *Regime-switching*, −191 [−472,+142] vs fixed (not significant).
  All reverse out-of-sample (83–100% paired wins).
- **Zero invariant violations** in 216 runs.
- **Latency:** decision p50 ≈ 30 µs, p99 < 1 ms; matching ≈ 37k orders/s.

**Environment:** Python 3.11.9, 12-thread laptop. OOS changes seeds, price level, volatility,
fees, latencies and LP width.

## 7. Trade-Off Analysis & Scalability Limits
- **Python over Rust:** development speed and auditability over latency.
- **One quote per side:** simpler queue logic, less depth captured.
- **Counting in-flight orders:** guarantees the ceiling; replacements stay small until cancels
  are acknowledged.
- **Wider toxic quotes:** worse per-lot adverse selection, lower total adverse cost.

**10× load:** the Python event loop and market-data fan-out saturate first; logs grow in memory.
**Fix:** a Rust kernel behind the same `Strategy` protocol, one process per instrument, logs
streamed to columnar storage.

## 8. AI Assistance Audit Log
**Tools:** Claude Code (Claude Opus 5.5 / Sonnet 5.5) for design, code, tests and docs, all
validated by tests and benchmarks.

- **Incomplete state machine:** the AI-written OMS allowed REJECTED only from PENDING_NEW. The
  first run raised `IllegalTransition` when an order cancelled before its ack was rejected.
  Fix: add PENDING_CANCEL→REJECTED, plus a race test.
- **"Toxicity tax":** the score used the raw posterior (prior mean 0.2), so quotes were always
  widened. Attribution showed half the volume and a loss to plain AS. Fix: score only the excess
  over the prior; in-sample PnL rose from 220 to 290.
- **Latency misdiagnosis:** a 3.5 ms p99 came from CPU oversubscription, not the agent; latency
  is now benchmarked in isolation.
