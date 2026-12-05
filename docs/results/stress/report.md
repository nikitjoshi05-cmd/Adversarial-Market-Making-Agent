# Market-making evaluation report

Config: `configs/stress.yaml` | runs: 36 | horizon: 300 s simulated per run | seeds: 5000..5003 | wall time: 21.0 s | workers: 6

Determinism digest (excl. wall-clock fields): `43a816992f821a80`

PnL is in ticks x lots, marked to the final mid. CI = 95% bootstrap over seeds. Adverse@1s = mean per-lot mid move against us 1 s after our fills (negative = we were picked off). Sharpe = mean/sd of 10 s PnL increments scaled to 1 h.

## Overall (all scenarios pooled)

| Strategy | n | Mean PnL [95% CI] | Sharpe (1h) | Max DD | Adverse@1s | Invariant violations |
|---|---:|---|---:|---:|---:|---:|
| Fixed spread | 12 | -945 [-1991, 153] | 1.90 | 1721 | -2.341 | 0 |
| Avellaneda-Stoikov | 12 | -1062 [-1614, -472] | -2.80 | 1197 | -3.457 | 0 |
| Full agent | 12 | -206 [-652, 206] | 6.09 | 558 | -6.781 | 0 |

## Paired comparison: full agent minus baseline (same seeds)

| Scenario | vs | Mean PnL diff [95% CI] | Win rate | Drawdown diff |
|---|---|---|---:|---:|
| flash_crash | Fixed spread | +1691 [+1013, +2099] | 100% | -1661 |
| flash_crash | Avellaneda-Stoikov | +1258 [+437, +1862] | 75% | -1148 |
| sniper_swarm | Fixed spread | +1599 [+1309, +1889] | 100% | -1600 |
| sniper_swarm | Avellaneda-Stoikov | +928 [+506, +1349] | 100% | -738 |
| spoof_storm | Fixed spread | -1074 [-1391, -860] | 0% | -226 |
| spoof_storm | Avellaneda-Stoikov | +382 [+286, +479] | 100% | -32 |

## Per scenario

| Scenario | Strategy | Mean PnL [95% CI] | Sharpe | Max DD | Spread capt. | Inventory PnL | Adverse@1s | Volume | Adversary share | Mean abs inv | Kill-switch runs | Violations |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| flash_crash | Fixed spread | -2471 [-2777, -2166] | -4.90 | 2562 | 772 | -3275 | -4.185 | 803 | 84% | 3.4 | 4 | 0 |
| flash_crash | Avellaneda-Stoikov | -2038 [-2104, -1992] | -7.81 | 2049 | 1071 | -3142 | -5.400 | 694 | 81% | 1.5 | 4 | 0 |
| flash_crash | Full agent | -780 [-1561, -145] | -4.77 | 901 | 205 | -988 | -12.644 | 53 | 85% | 3.0 | 1 | 0 |
| sniper_swarm | Fixed spread | -2048 [-2384, -1717] | -5.95 | 2338 | 724 | -2802 | -2.504 | 754 | 63% | 9.7 | 4 | 0 |
| sniper_swarm | Avellaneda-Stoikov | -1376 [-1859, -997] | -9.55 | 1476 | 1266 | -2677 | -4.026 | 719 | 65% | 2.4 | 1 | 0 |
| sniper_swarm | Full agent | -448 [-648, -249] | -3.65 | 738 | 313 | -767 | -7.226 | 124 | 68% | 5.6 | 0 | 0 |
| spoof_storm | Fixed spread | 1684 [1486, 1922] | 16.54 | 262 | 2269 | -681 | -0.335 | 1917 | 73% | 21.2 | 0 | 0 |
| spoof_storm | Avellaneda-Stoikov | 227 [182, 261] | 8.97 | 68 | 938 | -758 | -0.947 | 941 | 76% | 2.7 | 0 | 0 |
| spoof_storm | Full agent | 610 [531, 687] | 26.69 | 36 | 817 | -236 | -0.474 | 568 | 65% | 2.1 | 0 | 0 |

## Performance

- Agent decision latency (median over runs): p50 28.4 us, p99 1415.8 us, p99.9 2277.0 us
- Simulator throughput: 33,140 events/s per process; 4,349,044 events total

## Charts

![PnL by scenario](pnl_by_scenario.png)

![Markout curve](markouts.png)

![Sample path](sample_path.png)

