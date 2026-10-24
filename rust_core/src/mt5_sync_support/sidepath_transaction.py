"""Compatibility alias for the canonical delivery publication transaction.

The implementation lives with the public delivery pipeline so importing
``chan_recursive_engine`` never depends on ``rust_core/src`` being on
``PYTHONPATH``.  Replacing this module object, rather than copying names, keeps
legacy imports and monkeypatches bound to the same canonical globals.
"""

from __future__ import annotations

import sys

from chan_recursive_engine.pipeline import publication_transaction as _canonical


sys.modules[__name__] = _canonical
