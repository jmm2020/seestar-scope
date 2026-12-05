"""Shared support for tests that must import view modules without heavy deps.

Some views pull in cv2/numpy/PIL transitively (dashboard -> utils.coordinates ->
utils.image_processing). Test modules that only exercise pure logic stub those
packages so the import succeeds.

The previous pattern was::

    sys.modules.setdefault("cv2", MagicMock())

which is wrong whenever the real package *is* installed: it unconditionally
poisons the process-wide module cache, so any test module that runs afterwards
silently gets a MagicMock instead of cv2. That is what made
test_seestar_imager::test_stacked_frame_to_jpeg_* fail only in a full-suite run
— test_dashboard.py, which sorts earlier, had already replaced cv2 — while both
passed when the file ran alone.

stub_missing_modules() only substitutes a package that genuinely cannot be
imported, so the suite is order-independent.
"""

import importlib
import sys
from unittest.mock import MagicMock


def stub_missing_modules(names) -> None:
    """Register MagicMock stand-ins for packages that are not installed."""
    for name in names:
        if name in sys.modules:
            continue
        try:
            importlib.import_module(name)
        except ImportError:
            sys.modules[name] = MagicMock()


HEAVY_STUBS = (
    "numpy",
    "PIL",
    "PIL.Image",
    "scipy",
    "skimage",
    "cv2",
    "sep",
    "photutils",
    "astroalign",
    "lacosmic",
    "utils.image_processing",
)
