"""The loop asks for the time instead of taking it, so weeks of it can be simulated in a second.

Most of this package already accepts `now` as an argument, because a decision that depends on an
unmockable clock cannot be tested. The ledger could not: it stamps every entry itself, and trust is
derived from those stamps - so a soak test that fast-forwards forty-five days would have written its
whole history at today's date and then asked whether a rollback was more than thirty days ago.

One indirection fixes that for everything. In normal use this is `time.time` with an extra function
call; under the soak it is a counter.
"""
from __future__ import annotations

import time

_source = time.time


def now() -> float:
    return _source()


def set_source(fn) -> None:
    """Point the whole loop at a different clock. The soak test does this; nothing else should."""
    global _source
    _source = fn


def real() -> None:
    set_source(time.time)
