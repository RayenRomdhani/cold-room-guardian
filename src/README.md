# src: the `coldroom` Python package

All the analysis code lives in `src/coldroom/`. Scripts, the dashboard, the notebook and the tests import it.

| Module | Role |
|---|---|
| `config.py` | every parameter, with ASSUMPTIONs labelled and sources cited |
| `twin.py`, `twin_v2.py` | v1 twin (the team's model, legacy-exact) and v2 twin (air/product nodes, Tunis ambient, defrost) |
| `detection.py`, `features.py` | normal profile, fault rules and Isolation Forest |
| `safetime.py`, `product.py` | power-cut safe-time methods and the food (virtual probe) forecast |
| `evaluation.py`, `validation.py` | detection campaign, safe-time sweep, PCM gain; checks against the literature |
| `restart.py`, `impact.py` | staggered restart; energy, cost, CO2 and payback |
| `alerts.py`, `haccp.py`, `io.py`, `plotstyle.py` | alert records, HACCP log, CSV I/O, figure style |

Install it in editable mode from the repository root with `pip install -e .`, then `import coldroom`.
