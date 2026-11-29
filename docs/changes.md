# Changes to earlier results

Entries are added here when a fix or the unified twin changes a number from the team's original scripts.

## Task 7: evaluation on the twin (`src/coldroom/evaluation.py`, `src/coldroom/product.py`)

### Detection thresholds on the v2 twin (`config.DETECTION_TWIN`)

The legacy `DetectionConfig` defaults are kept unchanged (the regression test needs them). On the v2
twin they raise false alarms on held-out normal runs, so a separate twin configuration is used. It is
produced by `evaluation.calibrate_detection(twin="v2")` from NORMAL runs only: the profile runs
(seeds 100, 8 x 24 h) and separate calibration runs (seeds 400, 5 x 48 h). The held-out runs
(seeds 200, 5 x 48 h) are not used, so the campaign's false-alarm count stays out of sample. No fault
data is used. For each parameter, in order, the most sensitive candidate with zero episodes of its
rule on the calibration runs is kept (grids in `EvaluationConfig.calibration`).

| Parameter | Legacy | Twin | Reason (systematic debugging on normal runs) |
|---|---|---|---|
| `k_event` | 4.0 | 7.0 | Timer defrost (4/day, 20 min, compressor forced off) makes OFF phases of about 35-40 min. The cycle power-cut rule (`t_off > mu + k sd`) fired on them: 9 episodes at k = 4, 7 at 5, 2 at 6, 0 at 7. With `defrost` off there are none. |
| `duty_rel` | 0.15 | 0.20 | No ambient probe, so there is no ambient compensation, and the afternoon peak of the Tunis summer ambient (15:00, +5.8 K) raises both duty and T_cond. The fouled-condenser rule fired around 17-18 h every day: 6 episodes at 0.10 and 0.15, 0 at 0.20. With `summer_ambient` off there are none. |
| `k_leak` | 3.0 | 1.0 | The diurnal ambient inflates the per-cycle duty spread (robust sd 0.14 against 0.011 at constant ambient). At k = 3 the leak rule needs a 6-h duty above 0.99, which it can never reach. There are zero normal episodes at every candidate, so the grid floor (1 robust sigma, a choice) is kept. |
| `tcond_ok_C` | 2.0 | 5.0 | T_cond follows the ambient (about 5.8 K), so "T_cond within 2 K of normal" fails every afternoon. There are zero normal episodes at every candidate, so the largest value is kept. It is capped at `tcond_fault_C` = 5 so the leak and fouled rules stay disjoint. |

A test checks that the frozen values equal a fresh calibration. Every other twin variant (v1, and
each ablation row) gets its own calibration on its own normal runs (`evaluation.twin_config`). On v1
this gives `k_event` 4, `duty_rel` 0.10, `k_leak` 1.0 and `tcond_ok_C` 5.0.

Remaining limitation (not tuned away): on v2 a refrigerant leak can still go undetected by the rules
within 36 h after onset. The leak's long, weak pull-down cycles also satisfy the door cycle rule, so
those cycles are masked as one-off events and are dropped from the leak rule. This is the legacy
cross-firing (audit), made worse by the hot afternoons. Lowering it would need a rule change (for
example ignoring the cycle door rule when a door contact is fitted) or an ambient probe, not a threshold.

### Refrigerant leak beyond the NIST range

The v2 leak power model (`leak_te_slope_K`, `leak_mflow_k`) is fitted to NIST [18] data up to 30 %
undercharge (about 19 % capacity loss). In the twin the loss grows by 1 % per hour of compressor
run time, so it passes about 30 % on day 2 of a leak run. Leak detection delays are evaluated
normally, but powers and energies of a leak beyond about 30 % loss are an extrapolation.

### Safe time on the product (virtual product probe)

The headline safety limit applies to the product node (8 degC headline, 4 degC sensitivity), but the
firmware measures the air only. `product.product_estimate` is a first-order lag of the measured air
with `tau_p = C_prod / h_ap` = 2.3 h, taken from `V2Params` (ASSUMPTION, `config.ProductProbeConfig`).
Physically it matches a food-simulant probe (a DS18B20 in a glycol bottle). `product.product_forecast`
runs the M2 air trajectory through that lag, with `UA = C_air / tau`, because on a two-node room the
OFF-cycle tau is the air-node constant (about 3.1 h on v2, against 7.4 h on v1).
The air model ignores the heat the product draws from the air, so it errs on the safe side. On a
lumped room (v1, `two_node` off) the product is the room, so the probe has no lag
(`config.LUMPED_PROBE`).

On v2 the legacy air Mc (with `SafeTimeConfig.C` = 400 kJ/K and the air-node tau) is very
pessimistic with PCM, because the implied UA is 36 W/K instead of 15 W/K. It is kept as the legacy
comparison row.

### Known limitation: Mc assumes fully frozen ice at the cut

M2 and M3 start the ice at `T_melt`, fully frozen. On v1 with 6 kg the ice is already 11.6 % melted
at the cut (thermostat cycles do not refreeze it), so Mc is about 12 min optimistic (234.7 against
222.5 min). `pcm_table` reports `T_pcm_at_cut`, `melt_frac_at_cut`, `Mc_8C_err_min` and a `mc_note`
for each case, and `safetime_on_twin` reports the PCM state at every cut.

### Other

* `safetime`: the forward model was refactored into `room_steps` / `first_crossing`, with
  `band_corners` and `live_estimate` shared with the product forecast. `true_safe_time` takes a
  `col` argument. The legacy step-5 regression is unchanged.
* `pcm_table(twin="v1")` reproduces legacy step 3 (`tests/reference/step3_summary.csv`) within 0.01.
