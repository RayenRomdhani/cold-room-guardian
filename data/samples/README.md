# Sample data (provisional)

Small CSV files in the common format of `docs/interfaces.md`, so the dashboard can be coded
before the unified twin exists.

They are produced by `scripts/make_samples.py` from the team's original model
(`tests/legacy`, `step2.simulate_faults` and `step3.simulate_pcm`). `mains_ok` and `event`
are derived from the scenario timing; ground-truth columns are dropped. Extra columns after
`event` (`scenario`, `fault_active`, `t_s`) may be ignored.

| File | Content |
|---|---|
| `normal_6h.csv` | 6 h of normal operation |
| `door_open.csv` | window 11:00 to 14:00 around a 30 min door opening at 12:00 (`door_open` event) |
| `power_cut_pcm_3kg.csv` | window 11:00 to 17:00 around a 4 h power cut at 12:00, with 3 kg of PCM (`power_cut`, `power_back` events) |

`run_all.py` will regenerate the scenario files from the unified twin in `data/generated/`;
use those once available. Sampling is one row every 10 s.
