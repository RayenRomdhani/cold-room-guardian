"""One figure style for every result figure (report and slides).

Font size, grid, resolution and the colour cycle come from :data:`coldroom.config.REPORT`;
scenario and PCM-case colours from :data:`coldroom.config.COLORS` (Okabe-Ito, colour-blind
safe), so the same scenario has the same colour in every figure.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from cycler import cycler  # noqa: E402

from coldroom.config import COLORS, OKABE_ITO, REPORT, ReportConfig  # noqa: E402


def apply(cfg: ReportConfig = REPORT) -> None:
    """Set the matplotlib defaults of the project figures (font, grid, dpi, colour cycle)."""
    plt.rcParams.update({
        "font.size": cfg.font_size,
        "axes.titlesize": cfg.font_size,
        "axes.labelsize": cfg.font_size,
        "legend.fontsize": cfg.font_size - 1,
        "xtick.labelsize": cfg.font_size - 1,
        "ytick.labelsize": cfg.font_size - 1,
        "axes.grid": True,
        "grid.alpha": 0.3,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.prop_cycle": cycler(color=list(OKABE_ITO)),
        "figure.dpi": cfg.dpi,
        "savefig.dpi": cfg.dpi,
        "savefig.bbox": "tight",
        "lines.linewidth": 1.6,
        "legend.frameon": False,
    })


def color(name: str) -> str:
    """Colour of a scenario or PCM case (``config.COLORS``).

    Raises:
        KeyError: ``name`` has no colour.
    """
    return COLORS[name]


def save(fig: plt.Figure, path: str | Path) -> Path:
    """Write ``fig`` as PNG at the configured dpi and close it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)
    return path
