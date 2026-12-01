# notebooks: the analysis notebook

[`cold_room_guardian.ipynb`](cold_room_guardian.ipynb) walks through the whole study: the problem, the
digital twin, fault detection, the food safe-time forecast, ice packs (PCM), staggered restart, impact
and the limits of the work. It is committed with its outputs, so it can be read directly on GitHub.

The notebook only reads what `scripts/run_all.py` wrote to `results/`; it runs no simulation itself.
`nbstyle.py` holds its display helpers (tables and figure captions).

To execute it again from the repository root:

```
jupyter nbconvert --to notebook --execute --inplace notebooks/cold_room_guardian.ipynb
```
