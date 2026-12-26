"""DrainCheck: find recurring charges in a bank CSV export, locally."""

from .detect import Series, detect_series, summarize
from .parse import ParseResult, Transaction, normalize_merchant, parse_files

__version__ = "0.1.0"

__all__ = [
    "ParseResult",
    "Series",
    "Transaction",
    "__version__",
    "detect_series",
    "normalize_merchant",
    "parse_files",
    "summarize",
]
