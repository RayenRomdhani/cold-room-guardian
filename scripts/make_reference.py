"""Regenerate the frozen reference outputs of the team's original scripts.

The scripts in ``tests/legacy`` are verbatim copies of the Group 2 code (steps 1 to 5).
This script runs them unchanged and stores their summary results in ``tests/reference``.
Later tests feed the same input data to the new library and compare against these files.

Run from anywhere::

    python scripts/make_reference.py [--out tests/reference]

Running it twice gives byte-identical files (gzip timestamps are fixed, line endings
are normalised to LF).
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import io
import json
import os
import re
import runpy
import sys
import tempfile
import warnings
from pathlib import Path
from typing import Iterator

os.environ["MPLBACKEND"] = "Agg"  # the legacy scripts call plt.show()
warnings.filterwarnings("ignore", message="FigureCanvasAgg is non-interactive")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.legacy import detection, safetime, step2, step3  # noqa: E402

NORMAL_SCRIPT = ROOT / "tests" / "legacy" / "normaloperation.py"


@contextlib.contextmanager
def _working_dir(path: Path) -> Iterator[None]:
    """Run a block with ``path`` as the current directory (legacy code writes relative paths)."""
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def _copy_text(src: Path, dst: Path) -> None:
    """Copy a text file, normalising line endings to LF."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes().replace(b"\r\n", b"\n"))


def _gzip_text(src: Path, dst: Path) -> None:
    """Gzip a text file with a fixed header (no timestamp, no file name) and LF line endings."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = src.read_bytes().replace(b"\r\n", b"\n")
    with open(dst, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
            gz.write(data)


def _write_json(obj: dict, dst: Path) -> None:
    """Write a dict as sorted, indented JSON with a trailing newline."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def reference_normal(out: Path) -> None:
    """Step 1: run ``normaloperation.py`` (it executes on import) and parse the printed values."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        runpy.run_path(str(NORMAL_SCRIPT), run_name="normaloperation")
    text = buffer.getvalue()

    def grab(pattern: str) -> tuple[float, ...]:
        match = re.search(pattern, text)
        if match is None:
            raise RuntimeError(f"pattern not found in normaloperation output: {pattern}")
        return tuple(float(g) for g in match.groups())

    n_on, n_off = grab(r"Complete ON periods : (\d+),\s+OFF periods: (\d+)")
    mean_on, std_on = grab(r"Mean ON time\s+: ([\d.]+) min\s+\(std ([\d.]+) min\)")
    mean_off, std_off = grab(r"Mean OFF time\s+: ([\d.]+) min\s+\(std ([\d.]+) min\)")
    (period,) = grab(r"Cycle period\s+: ([\d.]+) min")
    (duty,) = grab(r"Duty cycle\s+: ([\d.]+)")
    cv_on, cv_off = grab(r"CV on=([\d.]+), off=([\d.]+)")
    th_on, th_off, th_duty, ratio = grab(
        r"Theory: ON ([\d.]+) min, OFF ([\d.]+) min, duty ([\d.]+)\s+"
        r"\(UA\*\(T_out-T_set\)/Qc = ([\d.]+)\)")
    regular = re.search(r"Regular cycling: (YES|NO)", text)
    if regular is None:
        raise RuntimeError("'Regular cycling' line not found in normaloperation output")
    _write_json({
        "n_on_periods": int(n_on), "n_off_periods": int(n_off),
        "mean_on_min": mean_on, "std_on_min": std_on,
        "mean_off_min": mean_off, "std_off_min": std_off,
        "period_min": period, "duty": duty,
        "cv_on": cv_on, "cv_off": cv_off, "regular_cycling": regular.group(1),
        "theory_on_min": th_on, "theory_off_min": th_off, "theory_duty": th_duty,
        "ua_dT_over_qc": ratio,
    }, out / "normal_stats.json")


def reference_step2(out: Path, work: Path) -> None:
    """Step 2: five fault scenarios and their summary table."""
    with _working_dir(work), contextlib.redirect_stdout(io.StringIO()):
        step2.main()
    data = work / "data" / "processed"
    for scenario in step2.SCENARIOS:
        _gzip_text(data / f"{scenario}.csv", out / "step2" / f"{scenario}.csv.gz")
    _copy_text(data / "step2_summary.csv", out / "step2_summary.csv")


def reference_step3(out: Path, work: Path) -> None:
    """Step 3: power cut with no PCM, 3 kg and 6 kg of ice, and their summary table."""
    with _working_dir(work), contextlib.redirect_stdout(io.StringIO()):
        step3.main()
    data = work / "data" / "processed"
    for case in step3.CASES:
        _gzip_text(data / f"power_cut_{case}.csv", out / "step3" / f"power_cut_{case}.csv.gz")
    _copy_text(data / "step3_summary.csv", out / "step3_summary.csv")


def reference_step4(out: Path, work: Path) -> None:
    """Step 4: legacy detection pipeline on the legacy demo inputs (built-in simulator)."""
    buffer = io.StringIO()
    with _working_dir(work), contextlib.redirect_stdout(buffer):
        normal, faults, hold = detection.make_demo_inputs(str(work / "step4" / "input"))
        result = detection.run_pipeline(normal, faults, hold, str(work / "step4" / "out"),
                                        detection.Config(), auto_duty=True, plot=False)
    if "built-in simulator" not in buffer.getvalue():
        raise RuntimeError("legacy detection did not use its built-in simulator")
    produced = work / "step4" / "out"
    _copy_text(produced / "detection_summary.csv", out / "step4" / "detection_summary.csv")
    _copy_text(produced / "normal_profile.csv", out / "step4" / "normal_profile.csv")
    holdout = {key: int(value) for key, value in result["holdout"].items()}
    holdout["duty_rel_calibrated"] = float(result["cfg"].duty_rel)
    _write_json(holdout, out / "step4" / "holdout.json")


def reference_step5(out: Path, work: Path) -> None:
    """Step 5: legacy safe-time run on the legacy demo simulator, including the sweep."""
    cfg = safetime.Config()
    with _working_dir(work), contextlib.redirect_stdout(io.StringIO()):
        cases, truth, history = safetime.make_demo(str(work / "step5" / "input"), cfg)
        result = safetime.run(cases, history, cfg, str(work / "step5" / "out"), truth,
                              sweep=True, plot=False)
    produced = work / "step5" / "out"
    _copy_text(produced / "safe_time_results.csv", out / "step5" / "safe_time_results.csv")
    _copy_text(produced / "safe_time_sweep_summary.csv",
               out / "step5" / "safe_time_sweep_summary.csv")
    tau = {k: (v if isinstance(v, str) else float(v)) for k, v in result["tau"].items()}
    _write_json(tau, out / "step5" / "tau.json")


def main(argv: list[str] | None = None) -> None:
    """Rebuild every reference file from the legacy scripts."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "tests" / "reference",
                        help="output folder (default: tests/reference)")
    out = parser.parse_args(argv).out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, step in (("step1", lambda: reference_normal(out)),
                           ("step2", lambda: reference_step2(out, work)),
                           ("step3", lambda: reference_step3(out, work)),
                           ("step4", lambda: reference_step4(out, work)),
                           ("step5", lambda: reference_step5(out, work))):
            step()
            print(f"{name}: done")
    files = sorted(p for p in out.rglob("*") if p.is_file())
    print(f"{len(files)} files, {sum(p.stat().st_size for p in files) / 1024:.0f} KiB in {out}")


if __name__ == "__main__":
    main()
