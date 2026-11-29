# Changes to earlier results

Entries are added here when a fix or the unified twin changes a number from the team's original scripts.

## Task 7: evaluation on the twin (`src/coldroom/evaluation.py`, `src/coldroom/product.py`)

### Device design change: 4th DS18B20 as ambient probe

The device adds a fourth DS18B20 on the same 1-Wire bus as an ambient probe. It costs a few TND,
and firmware Task 11 includes it.

- Headline (`ambient="probe"`): the safe-time evaluation logs the twin's `T_out` through the same
  noise and DS18B20 quantisation as the other probes.
- Sensitivity row (`ambient="fallback"`): `T_out` is dropped, so the safe-time code falls back to
  `SafeTimeConfig.t_out` = 25 degC. This row shows why the probe matters. On v2 the product forecast
  to 8 degC then becomes 30-52 min optimistic, against +2 to +7 min with the probe.
- The detection rules still do not use the ambient (`T_out` is not a detection alias).

### Detection rule set on the twin (`config.TWIN_RULES`): direct-sensor gates

Two `DetectionConfig` switches were added. Both are False by default, so the legacy regression is
unchanged, and both are True in `TWIN_RULES` / `DETECTION_TWIN`.

- **`door_contact_gates_cycle_rule`**
  - The cycle rule infers a door from a long ON phase with a weak pull-down. When a door contact
    is logged, that inferred door flag counts only if the contact was open during that cycle.
  - Before this change, the long, weak cycles of a leak or a fouled condenser were flagged as door
    events. They raised false `door_open` alarms (every v2 fouled or leak run) and masked those
    cycles out of the leak rule.
  - Now 0 of the 10 fouled and leak runs (n = 5 each) raise `door_open`. The direct contact rule
    still detects every door opening (0.08 h).
- **`mains_gates_cut_rule`**
  - When `mains_ok` is logged (new `power_ok` role in the detection loader), the cycle power-cut
    rule (long OFF phase) and the trailing-run cut rule fire only if `mains_ok == 0` during that
    OFF phase.
  - The timer defrost no longer looks like a power cut, so `k_event` goes back to the legacy 4.0
    (recalibrated from normal data: 0 episodes at the first candidate). It was 7.0 before this fix.
  - The same flag also gates the direct power-cut rule (no current and air above the normal
    99.9th percentile + 0.5 K): it now counts only rows with `mains_ok == 0`. This was a
    controller ruling after fix round 1. The gate is physical and uses no fault data.
  - Before this gate, the direct rule fired once in the 70-day test block, during a 14:00 defrost.
    Now the rule false alarms in that block are 0, and the calibration is unchanged.

### Detection thresholds on the v2 twin (`config.DETECTION_TWIN`)

The legacy `DetectionConfig` defaults are unchanged. `evaluation.calibrate_detection(twin="v2")`
sets the twin values from NORMAL runs only:

- the profile runs (seeds 100, 8 x 24 h);
- separate calibration runs (seeds 400, 5 x 48 h).

| Parameter | Legacy | Twin | How |
|---|---|---|---|
| `k_event` | 4.0 | 4.0 | Grid, first value with 0 power-cut episodes. With the mains gate, defrost OFF phases no longer fire. |
| `duty_rel` | 0.15 | 0.20 | Grid, first value with 0 fouled-condenser episodes (6 episodes at 0.10 and at 0.15). There is no ambient compensation in detection, and the Tunis summer afternoon (+5.8 K at 15:00) raises both duty and T_cond. |
| `tcond_ok_C` | 2.0 | 5.0 | Largest normal 6-h T_cond deviation (5.87 K) + 0.5 K margin (ASSUMPTION), capped at `tcond_fault_C` = 5 so the leak and fouled rules stay disjoint. The cap is reached: on v2 the T_cond leg of the rules does not separate faults from hot afternoons. |
| `k_leak` | 3.0 | 1.24 | Largest normal 6-h leak statistic min(duty z, pull-down z) among windows inside the T_cond band (0.74 robust sigma) + 0.5 sigma margin (ASSUMPTION). |

`calibrate_detection` returns the log and the parameters it could not set (`uncalibrated`). The
ablation table shows that list for each variant; after the gates, it is empty for every variant.
On v1 the calibration gives `k_event` 4, `duty_rel` 0.10, `tcond_ok_C` 0.5 and `k_leak` 0.48. The v1
T_cond is constant, so its normal statistics are almost zero.

**Disclosure of the calibration process (review finding I1).**

- In the first round, `k_leak` = 1.0 and `tcond_ok_C` = 5.0 sat at the bounds of their grids, and
  normal data never selected them: every grid value gave 0 normal episodes.
- The `k_leak` grid was widened down to 1.0 after leak misses were seen on fault runs.
- The held-out block (seeds 200) was inspected while debugging.
- In this round both leak parameters come from the normal-window statistics above, with stated
  margins.
- The headline false alarms are counted on a fresh test block (seeds 600, 10 x 7 days = 70 days)
  that was never looked at while choosing thresholds.

**False alarms (v2, n = 5).**

| Block | Rules | Isolation Forest |
|---|---|---|
| Test block (70 days) | 0 episodes = 0 per 7 days (95 % upper bound 0.30, rule of three); 1 episode (0.10, bound 0.47) before the direct-rule mains gate | 0 episodes = 0 per 7 days (95 % upper bound 0.30) |
| Held-out block (10 days) | 0 | 0, but in-sample: the forest's threshold is set on this block, so this count is reported separately |
| Before fault onsets | 0 | 0 |

**Leak detection limit (pinned in the test).** With these thresholds, v2 detects the leak in 2 of 3
runs (test, 3 seeds) and 4 of 5 runs (n = 5), median 28 h after onset. In the missed run, the leak
statistic peaks at 1.13 sigma (k_leak = 1.24) within 36 h, at 22.6 % capacity loss. That is still
inside the normal summer variability. On v1, which has a constant ambient, every leak is found
after 6.4 h. The Isolation Forest on v2 detects almost nothing: 0 % of fouled, door and cut runs,
and 20 % of leaks (30 h).

### Refrigerant leak beyond the NIST range

The v2 leak power model (`leak_te_slope_K`, `leak_mflow_k`) is fitted to NIST [18] data up to 30 %
undercharge, which is about 19 % capacity loss. In the twin, the loss grows by 1 % per hour of
compressor run time, so it passes about 30 % on day 2 of a leak run. Leak detection delays are
evaluated normally (detection happens at 20-25 % loss). Powers and energies of a leak beyond about
30 % loss are an extrapolation.

### Safe time on the product (virtual product probe, two-node forecast)

The headline safety limit applies to the product node: 8 degC headline, 4 degC sensitivity. The
firmware measures the air only.

- **Virtual probe:** `product.product_estimate` is a first-order lag of the measured air, with
  `tau_p = C_prod / h_ap` = 2.3 h. It is physically a food-simulant probe.
- **Forecast:** `product.product_forecast` now integrates a two-node room with `safetime.room_steps`
  plus a product node:
  - air `C_air`, with `UA = C_air / tau` (tau from past OFF cycles, 3.06 h on v2: the air-node
    constant);
  - product `C_prod`, coupled to the air by `h_ap`;
  - cooling off;
  - ice as in M2.
  - `C_air`, `C_prod` and `h_ap` come from V2Params (ASSUMPTION, `config.ProductProbeConfig`).
- **Bias:** the first version (lagged air trajectory) was 22-26 min pessimistic at 8 degC. The
  two-node model is slightly optimistic on v2 (sweep of 8 cut offsets): +1.7 min with no PCM,
  +3.5 min with 3 kg, +6.5 min with 6 kg. The likely causes are the ambient rising after a noon
  cut and the partly melted ice.
- **Output keys** (stable for the alerts):
  - `prod_<L>C_min`: the forecast.
  - `prod_<L>C_lo_min` / `prod_<L>C_hi_min`: the empirical band, forecast - `margin_lo` and
    forecast + `margin_hi`. Margins are fitted by `evaluation.fit_margins` on separate cuts (seed
    block 6000, 90 % target). Both are NaN without margins.
  - `prod_<L>C_param_lo_min` / `prod_<L>C_param_hi_min`: parameter uncertainty only (tau +- 2 se x
    UA_pcm +- 20 %). This band covers 0-25 % of the true times at 8 degC.
- **Empirical band coverage on the sweep seeds** (8 degC, v2):

  | Case | Coverage | margin_lo |
  |---|---|---|
  | no PCM | 1.00 | 2.4 min |
  | 3 kg | 1.00 | 5.9 min |
  | 6 kg | 0.50 | 6.7 min |

  The 6 kg margin is fitted on only 8 cuts.
- **Headline PCM gain on the food:** taken from the sweep, as the true product time to 8 degC over
  8 cut offsets (`evaluation.pcm_gain_table`):

  | Case | Product time to 8 degC (mean +- sd) | Gain |
  |---|---|---|
  | no PCM | 137.9 +- 4.2 min | - |
  | 3 kg | 178.9 +- 5.3 min | +40.9 min |
  | 6 kg | 217.1 +- 9.5 min | +79.2 min |

  `pcm_table` stays for legacy parity only.
- **Legacy air Mc on a two-node room:** it uses `SafeTimeConfig.C` = 400 kJ/K with the air-node tau,
  which makes it very pessimistic with PCM (implied UA 36 W/K instead of 15 W/K). It is kept as the
  legacy comparison row.
- **Lumped room:** on v1, or with `two_node` off, the product is the room (`config.LUMPED_PROBE`).

### Known limitation: Mc assumes fully frozen ice at the cut

M2, M3 and the two-node forecast start the ice at `T_melt`, fully frozen.

- **v1, 6 kg:** the ice is already 11.6 % melted at the PCM-table cut (thermostat cycles do not
  refreeze it), so Mc is about 12 min optimistic (234.7 against 222.5 min).
- **v1 sweep:** the mean melt fraction at the cut is 0.32 at 6 kg, so the bias is +35 min and the
  worst case +60 min.
- **v2:** the ice is at most 3 % melted at the cut.
- `pcm_table` reports `T_pcm_at_cut`, `melt_frac_at_cut`, `Mc_8C_err_min` and a `mc_note` for each
  case, and `safetime_on_twin` reports the PCM state at every cut.

### Other

* `safetime`:
  * the forward model is `room_steps` (optional product node) and `first_crossing`;
  * `band_corners` and `live_estimate` are shared with the product forecast;
  * `error_stats` is shared by `sweep_stats` and `evaluation.safetime_stats`. An infinite forecast
    against a finite truth counts as optimistic (`n_inf`);
  * `true_safe_time` takes a `col` argument;
  * the legacy step-5 regression is unchanged.
* `detection`: `drift_windows`, `gate_flags` and `episode_counts` are public, and `run_pipeline`
  also returns the trained forest. The legacy step-4 regression is unchanged.
* `twin_v2.quantise` is a pure refactor and is reused by the ambient probe.
* `pcm_table(twin="v1")` reproduces legacy step 3 (`tests/reference/step3_summary.csv`) within 0.01.
* Seed blocks are checked to be disjoint in `EvaluationConfig.__post_init__`.
