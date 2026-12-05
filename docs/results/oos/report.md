# Market-making evaluation report

Config: `configs/oos.yaml` | runs: 90 | horizon: 300 s simulated per run | seeds: 1000..1005 | wall time: 58.1 s | workers: 6

Determinism digest (excl. wall-clock fields): `80e3ae8653b6e274`

PnL is in ticks x lots, marked to the final mid. CI = 95% bootstrap over seeds. Adverse@1s = mean per-lot mid move against us 1 s after our fills (negative = we were picked off). Sharpe = mean/sd of 10 s PnL increments scaled to 1 h.

## Overall (all scenarios pooled)

| Strategy | n | Mean PnL [95% CI] | Sharpe (1h) | Max DD | Adverse@1s | Invariant violations |
|---|---:|---|---:|---:|---:|---:|
| Fixed spread | 30 | -427 [-785, -65] | -0.88 | 1333 | -1.394 | 0 |
| Avellaneda-Stoikov | 30 | 375 [109, 626] | 14.75 | 358 | -1.515 | 0 |
| Full agent | 30 | 707 [518, 881] | 20.02 | 165 | -1.380 | 0 |

## Paired comparison: full agent minus baseline (same seeds)

| Scenario | vs | Mean PnL diff [95% CI] | Win rate | Drawdown diff |
|---|---|---|---:|---:|
| jumpy | Fixed spread | +943 [+397, +1320] | 83% | -1058 |
| jumpy | Avellaneda-Stoikov | +119 [-23, +227] | 83% | -51 |
| regime_switching | Fixed spread | +1700 [+940, +2292] | 83% | -1550 |
| regime_switching | Avellaneda-Stoikov | +161 [+23, +283] | 83% | -51 |
| spoofing | Fixed spread | +997 [+628, +1285] | 100% | -1027 |
| spoofing | Avellaneda-Stoikov | +497 [+392, +613] | 100% | -37 |
| stress | Fixed spread | +1609 [+1027, +2196] | 100% | -1789 |
| stress | Avellaneda-Stoikov | +766 [+343, +1159] | 100% | -818 |
| toxic | Fixed spread | +424 [+126, +839] | 100% | -415 |
| toxic | Avellaneda-Stoikov | +122 [+76, +163] | 100% | -7 |

## Per scenario

| Scenario | Strategy | Mean PnL [95% CI] | Sharpe | Max DD | Spread capt. | Inventory PnL | Adverse@1s | Volume | Adversary share | Mean abs inv | Kill-switch runs | Violations |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| jumpy | Fixed spread | -399 [-869, 97] | -1.08 | 1238 | 2918 | -3363 | -1.382 | 2321 | 55% | 29.1 | 0 | 0 |
| jumpy | Avellaneda-Stoikov | 426 [221, 607] | 6.76 | 231 | 2337 | -1937 | -1.583 | 1300 | 43% | 2.6 | 0 | 0 |
| jumpy | Full agent | 544 [373, 716] | 10.37 | 180 | 1258 | -725 | -1.456 | 576 | 39% | 3.1 | 0 | 0 |
| regime_switching | Fixed spread | -815 [-1436, -56] | -3.19 | 1631 | 3067 | -3932 | -1.485 | 2538 | 61% | 26.2 | 2 | 0 |
| regime_switching | Avellaneda-Stoikov | 724 [545, 902] | 19.86 | 133 | 2258 | -1561 | -1.204 | 1391 | 42% | 2.7 | 0 | 0 |
| regime_switching | Full agent | 885 [781, 997] | 25.45 | 82 | 1513 | -643 | -0.980 | 741 | 33% | 2.8 | 0 | 0 |
| spoofing | Fixed spread | 165 [-96, 472] | 0.77 | 1119 | 3835 | -3732 | -1.166 | 3134 | 67% | 26.4 | 0 | 0 |
| spoofing | Avellaneda-Stoikov | 665 [450, 892] | 16.80 | 129 | 2423 | -1790 | -1.279 | 1554 | 56% | 2.9 | 0 | 0 |
| spoofing | Full agent | 1162 [1009, 1336] | 28.35 | 92 | 1923 | -780 | -0.826 | 958 | 47% | 2.6 | 0 | 0 |
| stress | Fixed spread | -1762 [-2209, -1254] | -5.14 | 2195 | 2981 | -4790 | -2.002 | 2529 | 75% | 17.9 | 5 | 0 |
| stress | Avellaneda-Stoikov | -920 [-1409, -436] | -3.96 | 1224 | 2812 | -3763 | -2.608 | 1542 | 66% | 2.8 | 1 | 0 |
| stress | Full agent | -154 [-354, 46] | -2.07 | 406 | 716 | -875 | -2.986 | 299 | 63% | 3.3 | 0 | 0 |
| toxic | Fixed spread | 675 [329, 928] | 4.25 | 479 | 2364 | -1727 | -0.936 | 1922 | 44% | 27.2 | 0 | 0 |
| toxic | Avellaneda-Stoikov | 978 [933, 1018] | 34.27 | 72 | 1959 | -1006 | -0.902 | 1256 | 32% | 2.4 | 0 | 0 |
| toxic | Full agent | 1100 [1012, 1180] | 37.99 | 65 | 1564 | -480 | -0.650 | 798 | 22% | 2.5 | 0 | 0 |

## Performance

- Agent decision latency (median over runs): p50 31.0 us, p99 1552.7 us, p99.9 2572.7 us
- Simulator throughput: 25,497 events/s per process; 9,350,206 events total

## Charts

![PnL by scenario](pnl_by_scenario.png)

![Markout curve](markouts.png)

![Sample path](sample_path.png)

