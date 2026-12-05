# Market-making evaluation report

Config: `configs/default.yaml` | runs: 90 | horizon: 300 s simulated per run | seeds: 0..5 | wall time: 53.7 s | workers: 6

Determinism digest (excl. wall-clock fields): `28a0793b7c856be2`

PnL is in ticks x lots, marked to the final mid. CI = 95% bootstrap over seeds. Adverse@1s = mean per-lot mid move against us 1 s after our fills (negative = we were picked off). Sharpe = mean/sd of 10 s PnL increments scaled to 1 h.

## Overall (all scenarios pooled)

| Strategy | n | Mean PnL [95% CI] | Sharpe (1h) | Max DD | Adverse@1s | Invariant violations |
|---|---:|---|---:|---:|---:|---:|
| Fixed spread | 30 | 162 [-248, 557] | 4.71 | 842 | -1.149 | 0 |
| Avellaneda-Stoikov | 30 | 58 [-207, 288] | 15.20 | 335 | -1.220 | 0 |
| Full agent | 30 | 317 [210, 434] | 15.17 | 127 | -1.588 | 0 |

## Paired comparison: full agent minus baseline (same seeds)

| Scenario | vs | Mean PnL diff [95% CI] | Win rate | Drawdown diff |
|---|---|---|---:|---:|
| jumpy | Fixed spread | +139 [-306, +627] | 67% | -828 |
| jumpy | Avellaneda-Stoikov | +108 [-4, +263] | 83% | -136 |
| regime_switching | Fixed spread | -191 [-472, +142] | 33% | -328 |
| regime_switching | Avellaneda-Stoikov | -10 [-104, +69] | 67% | -7 |
| spoofing | Fixed spread | -625 [-948, -238] | 17% | -284 |
| spoofing | Avellaneda-Stoikov | +148 [+58, +241] | 83% | +5 |
| stress | Fixed spread | +1653 [+1301, +2041] | 100% | -1820 |
| stress | Avellaneda-Stoikov | +1099 [+640, +1635] | 100% | -892 |
| toxic | Fixed spread | -195 [-491, +191] | 17% | -316 |
| toxic | Avellaneda-Stoikov | -48 [-94, -4] | 17% | -12 |

## Per scenario

| Scenario | Strategy | Mean PnL [95% CI] | Sharpe | Max DD | Spread capt. | Inventory PnL | Adverse@1s | Volume | Adversary share | Mean abs inv | Kill-switch runs | Violations |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| jumpy | Fixed spread | -131 [-519, 291] | -0.73 | 1008 | 1611 | -1810 | -1.644 | 1358 | 50% | 25.3 | 0 | 0 |
| jumpy | Avellaneda-Stoikov | -101 [-302, 100] | -0.80 | 316 | 907 | -1038 | -1.742 | 604 | 41% | 2.4 | 0 | 0 |
| jumpy | Full agent | 8 [-107, 120] | -0.06 | 180 | 444 | -449 | -2.367 | 255 | 43% | 2.8 | 0 | 0 |
| regime_switching | Fixed spread | 650 [353, 885] | 8.16 | 370 | 1030 | -423 | -0.608 | 877 | 23% | 20.3 | 0 | 0 |
| regime_switching | Avellaneda-Stoikov | 469 [389, 546] | 30.70 | 49 | 778 | -338 | -0.677 | 583 | 20% | 2.1 | 0 | 0 |
| regime_switching | Full agent | 459 [358, 551] | 27.36 | 42 | 639 | -201 | -0.622 | 423 | 16% | 2.0 | 0 | 0 |
| spoofing | Fixed spread | 1382 [977, 1715] | 12.78 | 330 | 1620 | -306 | -0.454 | 1355 | 52% | 23.8 | 0 | 0 |
| spoofing | Avellaneda-Stoikov | 609 [559, 657] | 31.78 | 41 | 983 | -413 | -0.616 | 778 | 51% | 2.2 | 0 | 0 |
| spoofing | Full agent | 756 [702, 821] | 30.53 | 46 | 1060 | -340 | -0.540 | 722 | 52% | 2.2 | 0 | 0 |
| stress | Fixed spread | -1697 [-2001, -1322] | -4.62 | 2137 | 2280 | -4076 | -2.361 | 2073 | 80% | 17.8 | 4 | 0 |
| stress | Avellaneda-Stoikov | -1143 [-1674, -637] | -8.03 | 1209 | 1728 | -2936 | -2.362 | 1311 | 70% | 3.0 | 1 | 0 |
| stress | Full agent | -45 [-210, 103] | -0.85 | 317 | 282 | -334 | -3.728 | 153 | 68% | 3.6 | 0 | 0 |
| toxic | Fixed spread | 604 [169, 927] | 7.96 | 365 | 1126 | -570 | -0.679 | 960 | 27% | 17.7 | 0 | 0 |
| toxic | Avellaneda-Stoikov | 457 [417, 498] | 22.32 | 61 | 806 | -378 | -0.701 | 606 | 22% | 1.8 | 0 | 0 |
| toxic | Full agent | 409 [336, 482] | 18.84 | 49 | 691 | -306 | -0.682 | 482 | 21% | 2.2 | 0 | 0 |

## Performance

- Agent decision latency (median over runs): p50 29.1 us, p99 1859.7 us, p99.9 3813.6 us
- Simulator throughput: 22,934 events/s per process; 7,759,886 events total

## Charts

![PnL by scenario](pnl_by_scenario.png)

![Markout curve](markouts.png)

![Sample path](sample_path.png)

