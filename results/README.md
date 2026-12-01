# results: generated figures, tables and key numbers

Everything in this folder is written by `python scripts/run_all.py`. Do not edit it by hand.

| Files | Content |
|---|---|
| `fig0_*.png` to `fig9_*.png` | figures of the report, the notebook and the slides |
| `table_*.csv` | detection, safe time, PCM, restart, impact, validation and ablation tables |
| `key_numbers.json` | every headline number with its key; the README, report and Q&A quote these keys |
| `safetime_margins.json` | margins used by the live safe-time forecast |

After a new run, refresh the README with `python scripts/make_readme_table.py`.
`python scripts/run_all.py --quick` overwrites this folder with a smaller run; rerun the full
pipeline before quoting numbers.
