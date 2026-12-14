"""Conservative check for a literal, fully specified calendar date."""

import re
from datetime import date


def contains_explicit_date(evidence: str, expected: date) -> bool:
    parts = re.findall(r"(?<!\d)(\d{1,4})[./-](\d{1,2})[./-](\d{2,4})(?!\d)", evidence)
    for first, month, last in parts:
        a, b, c = int(first), int(month), int(last)
        try:
            actual = (
                date(a, b, c) if a >= 1000 else date(c + 2000 if c < 100 else c, b, a)
            )
        except ValueError:
            continue
        if actual == expected:
            return True
    return False
