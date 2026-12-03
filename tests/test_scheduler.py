import dataclasses
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from autopost.models import DriveFile
from autopost.scheduler import plan_run, project_queue, upcoming_slots


def f(file_id):
    return DriveFile(id=file_id, name=f"{file_id}.mp4", created_time="2026-11-01T00:00:00Z")


def utc(day, h, m=0):
    return datetime(2026, 11, day, h, m, tzinfo=timezone.utc)


# conftest cfg: Asia/Dhaka (UTC+6); shorts 10:00/13:00 -> 04:00/07:00 UTC, video 18:00 -> 12:00 UTC


def test_fills_today_and_tomorrow_in_time_order(cfg):
    jobs = plan_run(utc(19, 0), cfg, [f("v1"), f("v2"), f("v3")], [f("s1"), f("s2"), f("s3"), f("s4"), f("s5")])
    assert [(j.kind, j.file.id, j.publish_at) for j in jobs] == [
        ("short", "s1", utc(19, 4)),
        ("short", "s2", utc(19, 7)),
        ("video", "v1", utc(19, 12)),
        ("short", "s3", utc(20, 4)),
        ("short", "s4", utc(20, 7)),
        ("video", "v2", utc(20, 12)),
    ]


def test_late_run_fills_remaining_and_next_day_slots(cfg):
    # run starts 14:00 Dhaka (hours late): today's 18:00 plus all of tomorrow
    jobs = plan_run(utc(19, 8), cfg, [f("v1"), f("v2")], [f("s1"), f("s2")])
    assert [(j.file.id, j.publish_at) for j in jobs] == [
        ("v1", utc(19, 12)),
        ("s1", utc(20, 4)),
        ("s2", utc(20, 7)),
        ("v2", utc(20, 12)),
    ]


def test_run_after_all_of_todays_slots_still_fills_tomorrow(cfg):
    jobs = plan_run(utc(19, 16), cfg, [f("v1")], [f("s1")])  # 22:00 Dhaka
    assert [(j.file.id, j.publish_at) for j in jobs] == [("s1", utc(20, 4)), ("v1", utc(20, 12))]


def test_taken_slots_are_not_filled_again(cfg):
    taken = [utc(19, 4), utc(19, 12)]
    jobs = plan_run(utc(19, 0), cfg, [f("v1")], [f("s1")], taken=taken)
    assert [(j.file.id, j.publish_at) for j in jobs] == [("s1", utc(19, 7)), ("v1", utc(20, 12))]


def test_taken_slots_match_across_timezone_offsets(cfg):
    taken = [utc(19, 12).astimezone(ZoneInfo("Asia/Dhaka"))]
    jobs = plan_run(utc(19, 0), cfg, [f("v1")], [], taken=taken)
    assert [j.publish_at for j in jobs] == [utc(20, 12)]


def test_slot_too_close_to_now_is_skipped(cfg):
    jobs = plan_run(utc(19, 11, 50), cfg, [f("v1")], [])  # 10 minutes before the 12:00 UTC slot
    assert [j.publish_at for j in jobs] == [utc(20, 12)]


def test_empty_queues_give_no_jobs(cfg):
    assert plan_run(utc(19, 0), cfg, [], []) == []


def test_kind_without_slots_does_not_loop_forever(cfg):
    videos_only = dataclasses.replace(cfg, short_slots=())
    jobs = project_queue(utc(19, 0), videos_only, [f("v1")], [f("s1")])
    assert [j.file.id for j in jobs] == ["v1"]


def test_publish_at_is_utc(cfg):
    jobs = plan_run(utc(19, 0), cfg, [f("v1")], [])
    assert jobs[0].publish_at.tzinfo == timezone.utc


@pytest.mark.parametrize(
    "day, expected_utc_hour",
    [(date(2026, 7, 15), 22), (date(2026, 11, 19), 23)],  # EDT = UTC-4, EST = UTC-5
)
def test_publish_at_respects_dst(cfg, day, expected_utc_hour):
    ny = dataclasses.replace(cfg, timezone=ZoneInfo("America/New_York"), video_slots=(time(18, 0),), short_slots=())
    now = datetime(day.year, day.month, day.day, 12, 0, tzinfo=timezone.utc)  # 07:00/08:00 local
    jobs = plan_run(now, ny, [f("v1")], [])
    assert [j.publish_at for j in jobs] == [
        datetime(day.year, day.month, day.day, expected_utc_hour, 0, tzinfo=timezone.utc)
    ]


def test_upcoming_slots_with_day_limit(cfg):
    slots = list(upcoming_slots(utc(19, 0), cfg, days=1))
    assert [when for when, _ in slots] == [utc(19, 4), utc(19, 7), utc(19, 12)]


def test_project_queue_spreads_files_over_following_days(cfg):
    cfg = dataclasses.replace(cfg, video_slots=(time(9, 0), time(18, 0)), short_slots=(), daily_cap=2)
    tz = cfg.timezone
    files = [f(str(i)) for i in range(1, 6)]
    now = datetime(2026, 11, 26, 12, 0, tzinfo=tz)  # 09:00 already passed today
    jobs = project_queue(now, cfg, files, [])
    got = [(j.file.id, j.publish_at.astimezone(tz).strftime("%m-%d %H:%M")) for j in jobs]
    assert got == [
        ("1", "11-26 18:00"),
        ("2", "11-27 09:00"),
        ("3", "11-27 18:00"),
        ("4", "11-28 09:00"),
        ("5", "11-28 18:00"),
    ]


def test_project_queue_skips_taken_slots(cfg):
    cfg = dataclasses.replace(cfg, video_slots=(time(18, 0),), short_slots=(), daily_cap=1)
    now = datetime(2026, 11, 26, 12, 0, tzinfo=cfg.timezone)
    taken = [datetime(2026, 11, 26, 18, 0, tzinfo=cfg.timezone)]
    jobs = project_queue(now, cfg, [f("1")], [], taken=taken)
    assert jobs[0].publish_at == datetime(2026, 11, 27, 18, 0, tzinfo=cfg.timezone).astimezone(timezone.utc)


def test_project_queue_without_slots_returns_nothing(cfg):
    cfg = dataclasses.replace(cfg, video_slots=(), short_slots=())
    assert project_queue(utc(26, 12), cfg, [f("1")], []) == []


def test_lead_time_is_positive():
    from autopost.scheduler import LEAD_TIME

    assert LEAD_TIME > timedelta(0)
