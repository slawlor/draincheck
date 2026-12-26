"""DrainCheck: find recurring charges in a bank export, locally.

Supports CSV, OFX/QFX, and QIF exports. No network code, no dependencies.
"""

from .calendar import to_ics
from .cancel import cancellation_hint
from .detect import Series, detect_series, summarize
from .parse import ParseResult, Transaction, normalize_merchant, parse_files
from .state import diff_snapshots, format_diff, load_state, save_state, snapshot

__version__ = "0.2.0"

__all__ = [
    "ParseResult",
    "Series",
    "Transaction",
    "__version__",
    "cancellation_hint",
    "detect_series",
    "diff_snapshots",
    "format_diff",
    "load_state",
    "normalize_merchant",
    "parse_files",
    "save_state",
    "snapshot",
    "summarize",
    "to_ics",
]
