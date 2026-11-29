"""Write the provisional sample CSVs in ``data/samples`` from the legacy model.

The samples come from the team's original Group 2 code (``tests/legacy``). They only
exist so that the dashboard team can code against the common CSV format; the unified
twin will regenerate scenario files in ``data/generated/``.

Run from anywhere::

    python scripts/make_samples.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from tests.legacy import step2, step3  # noqa: E402

COMMON = ["timestamp", "T_room", "T_evap", "T_cond", "door_open", "current_A",
          "compressor_on", "mains_ok", "event"]
EXTRA = ["scenario", "fault_active", "t_s"]
GROUND_TRUTH = ["T_room_true", "T_pcm", "melt_frac"]


def _transition_events(col: pd.Series, name: str) -> pd.Series:
    """Return ``name`` on rows where ``col`` goes from 0 to 1, else an empty string."""
    rise = (col.diff().fillna(0) > 0)
    return rise.map({True: name, False: ""})


def finalize(df: pd.DataFrame, scenario: str, cut: tuple[float, float] | None,
             window_h: tuple[float, float]) -> pd.DataFrame:
    """Add mains_ok, event and fault_active; drop ground truth; keep a time window.

    ``cut`` is the (start_s, end_s) of the power cut, ``window_h`` the (start, end)
    of the kept window in hours. Events are derived on the full frame so the window
    does not hide a transition.
    """
    df = df.copy()
    t0 = df["t_s"] - step2.dt  # time at the start of each step
    if cut is None:
        df["mains_ok"] = 1
    else:
        df["mains_ok"] = (~((t0 >= cut[0]) & (t0 < cut[1]))).astype(int)
    cut_ev = _transition_events(1 - df["mains_ok"], "power_cut")
    back_ev = _transition_events(df["mains_ok"], "power_back")
    door_ev = _transition_events(df["door_open"], "door_open")
    df["event"] = [a or b or c for a, b, c in zip(cut_ev, back_ev, door_ev)]
    df["scenario"] = scenario
    if "fault_active" not in df:
        df["fault_active"] = 0
    df = df.drop(columns=[c for c in GROUND_TRUTH if c in df])
    keep = (df["t_s"] > window_h[0] * 3600) & (df["t_s"] <= window_h[1] * 3600)
    return df.loc[keep, COMMON + EXTRA].reset_index(drop=True)


def write(df: pd.DataFrame, path: Path) -> None:
    """Write a sample with ISO timestamps and three decimals."""
    out = df.copy()
    out["timestamp"] = out["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%S")
    out.to_csv(path, index=False, float_format="%.3f")
    print(f"{path.relative_to(ROOT)}: {len(out)} rows, {path.stat().st_size / 1024:.0f} kB")


def main() -> None:
    """Generate the three sample files."""
    out_dir = ROOT / "data" / "samples"
    out_dir.mkdir(parents=True, exist_ok=True)

    normal = step2.simulate_faults("normal", hours=6, seed=1)
    write(finalize(normal, "normal", None, (0, 6)), out_dir / "normal_6h.csv")

    onset = step2.ONSET_H
    door = step2.simulate_faults("door_open", hours=14, onset_h=onset, seed=1)
    write(finalize(door, "door_open", None, (onset - 1, onset + 2)),
          out_dir / "door_open.csv")

    cut_start = step3.PCM_ONSET_H * 3600.0
    cut_end = cut_start + step3.PCM_CUT_H * 3600.0
    pcm = step3.simulate_pcm(3.0, seed=1)
    pcm["door_open"] = 0
    write(finalize(pcm, "power_cut_pcm_3kg", (cut_start, cut_end),
                   (step3.PCM_ONSET_H - 1, step3.PCM_ONSET_H + step3.PCM_CUT_H + 1)),
          out_dir / "power_cut_pcm_3kg.csv")


if __name__ == "__main__":
    main()
