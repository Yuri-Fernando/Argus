"""Relógio e gerador de IDs injetáveis: o mesmo código roda em produção local e de forma
determinística nos testes e no cenário de demonstração."""
from __future__ import annotations

import itertools
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable


def parse_ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Clock:
    """Relógio real por padrão; ``FixedClock`` para testes."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc).replace(microsecond=0)

    def now_iso(self) -> str:
        return iso(self.now())


class FixedClock(Clock):
    def __init__(self, start: str = "2026-11-04T12:00:00Z") -> None:
        self._now = parse_ts(start)

    def now(self) -> datetime:
        return self._now

    def advance(self, **delta: float) -> datetime:
        self._now += timedelta(**delta)
        return self._now

    def set(self, value: str) -> None:
        self._now = parse_ts(value)


def sequential_ids(prefix: str) -> Callable[[], str]:
    counter = itertools.count(1)
    return lambda: f"{prefix}-{next(counter):04d}"


def random_ids(prefix: str) -> Callable[[], str]:
    return lambda: f"{prefix}-{uuid.uuid4().hex[:12]}"
