"""One rule for the window backend of the interactive tools (labelling, control points)."""

import sys


def choose_backend(platform=None):
    """macosx on a Mac, TkAgg everywhere else. Based on the system, not the current backend:
    the pipeline sets the non-interactive Agg backend when it loads."""
    return "macosx" if (platform or sys.platform) == "darwin" else "TkAgg"


def use_interactive_backend():
    import matplotlib
    matplotlib.use(choose_backend(), force=True)
