"""Map upcoming time slots onto the next files in each queue.

GitHub's scheduled runs can start hours late, so every run fills all free slots in the
next HORIZON_DAYS days (slots already used by earlier runs come from the ledger).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Iterator, Optional

from autopost.config import Config
from autopost.models import DriveFile, Job

HORIZON_DAYS = 2  # today and tomorrow (local days)
LEAD_TIME = timedelta(minutes=20)  # publishAt must still be in the future when the upload finishes


def _day_slots(day: date, cfg: Config) -> list[tuple[datetime, str]]:
    slots = [(datetime.combine(day, t, tzinfo=cfg.timezone), "video") for t in cfg.video_slots]
    slots += [(datetime.combine(day, t, tzinfo=cfg.timezone), "short") for t in cfg.short_slots]
    slots.sort(key=lambda slot: (slot[0], slot[1]))
    return slots


def upcoming_slots(
    now: datetime, cfg: Config, taken: Iterable[datetime] = (), days: Optional[int] = None
) -> Iterator[tuple[datetime, str]]:
    """Free (UTC time, kind) slots later than now + LEAD_TIME, day by day. days=None never stops."""
    taken_utc = {when.astimezone(timezone.utc) for when in taken}
    earliest = now + LEAD_TIME
    day = now.astimezone(cfg.timezone).date()
    counted = 0
    while days is None or counted < days:
        for when, kind in _day_slots(day, cfg):
            when_utc = when.astimezone(timezone.utc)
            if when_utc > earliest and when_utc not in taken_utc:
                yield when_utc, kind
        day += timedelta(days=1)
        counted += 1


def _assign(
    slots: Iterator[tuple[datetime, str]], cfg: Config, videos: list[DriveFile], shorts: list[DriveFile]
) -> list[Job]:
    queues = {"video": list(videos), "short": list(shorts)}
    has_slots = {"video": bool(cfg.video_slots), "short": bool(cfg.short_slots)}
    jobs: list[Job] = []
    for when, kind in slots:
        if not any(queues[k] and has_slots[k] for k in queues):
            break
        if queues[kind]:
            jobs.append(Job(kind=kind, file=queues[kind].pop(0), publish_at=when))
    return jobs


def plan_run(
    now: datetime,
    cfg: Config,
    videos: list[DriveFile],
    shorts: list[DriveFile],
    taken: Iterable[datetime] = (),
    horizon_days: int = HORIZON_DAYS,
) -> list[Job]:
    """Jobs for this run: every free slot in the next horizon_days days, in time order."""
    return _assign(upcoming_slots(now, cfg, taken, days=horizon_days), cfg, videos, shorts)


def project_queue(
    now: datetime,
    cfg: Config,
    videos: list[DriveFile],
    shorts: list[DriveFile],
    taken: Iterable[datetime] = (),
) -> list[Job]:
    """Expected publish slot for every queued file, continuing day after day until the queues are empty."""
    if not cfg.video_slots and not cfg.short_slots:
        return []
    return _assign(upcoming_slots(now, cfg, taken), cfg, videos, shorts)
