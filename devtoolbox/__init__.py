import sys
from pathlib import Path

_candidates = [Path(__file__).resolve().parent.parent / "vendor"]
_meipass = getattr(sys, "_MEIPASS", None)
if _meipass:
    _candidates += [Path(_meipass) / "vendor", Path(_meipass) / "devtoolbox" / "vendor"]
for _vendor in _candidates:
    if _vendor.is_dir() and str(_vendor) not in sys.path:
        sys.path.insert(0, str(_vendor))

__version__ = "1.0.0"
