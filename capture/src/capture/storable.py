"""What PostgreSQL's text and jsonb can't hold, replaced where it comes in. A UART read at a wrong speed gives NULs, and
one of them would make the database refuse everything that's written with it."""

from __future__ import annotations

import math
import re

_REFUSED = re.compile("[\0\ud800-\udfff]")  # NUL, and halves of a surrogate pair (JSON can carry them)


def text(s: str) -> str:
    return _REFUSED.sub("�", s)


def data(v):
    """The same for what goes into a jsonb. JSON has no NaN and no infinity either: None."""
    if isinstance(v, str):
        return text(v)
    if isinstance(v, dict):
        return {text(str(k)): data(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [data(x) for x in v]
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v
