import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

from src.schemas.research import ToolCitation

_NUMBER = re.compile(r"\d+(?:\.\d+)?")


class GroundingError(ValueError):
    """Raised when narrative cites a number that tools did not produce."""


def grounded_values(
    citations: Iterable[ToolCitation],
    extra: Iterable[Decimal | str] = (),
) -> set[str]:
    values: set[str] = set()
    for citation in citations:
        values.update(_normalized_numbers(citation.summary))
    for item in extra:
        values.update(_normalized_numbers(str(item)))
    return values


def assert_numbers_grounded(text: str, allowed: set[str]) -> None:
    claimed = _normalized_numbers(text)
    missing = sorted(claimed - allowed)
    if missing:
        raise GroundingError("ungrounded numeric claim: " + ", ".join(missing))


def _normalized_numbers(text: str) -> set[str]:
    found: set[str] = set()
    for raw in _NUMBER.findall(text):
        try:
            found.add(_normalize(Decimal(raw)))
        except InvalidOperation:
            continue
    return found


def _normalize(value: Decimal) -> str:
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
