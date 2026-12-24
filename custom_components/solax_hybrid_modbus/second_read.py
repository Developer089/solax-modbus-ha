"""Confirmation of a suspicious poll by a second read (pure, no Home Assistant).

The onset of quarantine, fresh corruption evidence or a newly rejected key
triggers one immediate reread before publication. Persistent hard rejections
without new evidence do not double traffic on every poll:

* a corrupted answer does not repeat itself, so a clean second read is used
  instead of the first: no value is delayed and nothing is lost;
* a second read that shows the same contradiction (a relation near its
  limit, a register that keeps reporting nonsense) is a real state: the
  validator judges its values one by one, holds or rejects the contradicted
  ones, and does not discard the poll;
* a second read that is corrupted as well is discarded too.

The validator is rolled back to its state before the first read, so the
first read leaves no trace in counters, cross-check history or confirmations;
it is only recorded as one rejected poll.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any

from .validation import DataValidator, ValidationResult

_LOGGER = logging.getLogger(__name__)

FIRST_DISCARDED = "first read discarded; second read used"
CONFIRMED = "second read shows the same; values judged one by one"
DISCARDED = "discarded after a second read"
SECOND_FAILED = "second read failed"


@dataclass(slots=True)
class SecondReadStats:
    """Counters for diagnostics."""

    rereads: int = 0
    first_read_discarded: int = 0
    confirmed: int = 0
    discarded: int = 0
    second_read_failed: int = 0


@dataclass(slots=True)
class Outcome:
    """The result to publish and the raw reading it came from."""

    result: ValidationResult
    raw: Mapping[str, Any]
    # The rejected reading, for diagnostics (None if the first was accepted).
    rejected: dict[str, Any] | None = None


def _rejected(raw: Mapping[str, Any], result: ValidationResult, at: datetime,
              outcome: str) -> dict[str, Any]:
    details = [r.detail for r in result.rejections if r.key == "*"]
    return {
        "at": at,
        "outcome": outcome,
        "detail": details[-1] if details else None,
        "evidence": list(result.evidence),
        "raw": dict(raw),
    }


def _suspicious(result: ValidationResult, before: set[str]) -> bool:
    """Retry fresh evidence or a newly rejected key, including the whole poll."""
    if result.evidence:
        return True
    # Quarantine adds "*". Retry its onset, but not every poll of the
    # same persistent hard rejections without fresh corruption evidence.
    return any(r.key not in before for r in result.rejections)


class SecondReader:
    """Validates polls and reads once more when one looks corrupted."""

    def __init__(self) -> None:
        """Initialize."""
        self.stats = SecondReadStats()
        # Keys rejected in the last published poll: a lasting state of these
        # is not new and does not cost a second read in every poll.
        self._rejected_before: set[str] = set()

    async def validate(
        self,
        validator: DataValidator,
        raw: Mapping[str, Any],
        now: datetime,
        read: Callable[[], Awaitable[tuple[Mapping[str, Any], datetime]]],
    ) -> Outcome:
        """Validate ``raw``; if it looks corrupted, read once more."""
        outcome = await self._validate(validator, raw, now, read)
        self._rejected_before = {r.key for r in outcome.result.rejections}
        return outcome

    async def _validate(
        self,
        validator: DataValidator,
        raw: Mapping[str, Any],
        now: datetime,
        read: Callable[[], Awaitable[tuple[Mapping[str, Any], datetime]]],
    ) -> Outcome:
        stats = self.stats
        saved = validator.checkpoint()
        first = validator.process(raw, now)
        if not _suspicious(first, self._rejected_before):
            return Outcome(first, raw)
        validator.rollback(saved)
        stats.rereads += 1
        try:
            second, now2 = await read()
        except Exception as err:  # noqa: BLE001 - keep the verdict of the first read
            _LOGGER.debug("Second read failed: %s", err)
            stats.second_read_failed += 1
            result = validator.process(raw, now)
            rejected = _rejected(raw, result, now, SECOND_FAILED) if result.quarantined else None
            return Outcome(result, raw, rejected)
        # An identical answer proves nothing: it may be the same stale frame.
        confirmed = first.evidence if second != raw else []
        result = validator.process(second, now2, confirmed=confirmed)
        if result.quarantined:
            stats.discarded += 1
            return Outcome(result, second, _rejected(second, result, now2, DISCARDED))
        if result.reproduced or (
            not first.quarantined and {r.key for r in result.rejections} >= {
                r.key for r in first.rejections
            }
        ):
            # The first read was real as well; only the newer one is used.
            stats.confirmed += 1
            return Outcome(result, second, _rejected(raw, first, now, CONFIRMED))
        stats.first_read_discarded += 1
        validator.record_discarded_read(first, FIRST_DISCARDED)
        return Outcome(result, second, _rejected(raw, first, now, FIRST_DISCARDED))
