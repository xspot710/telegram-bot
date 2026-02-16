from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

from .wage_repo import fetch_work_sessions, fetch_breaks_for_sessions, WorkSessionRow, BreakRow


@dataclass(frozen=True)
class WeekRange:
    week_start_local: str  # YYYY-MM-DD (Mon)
    week_end_local: str    # YYYY-MM-DD (Sun)
    start_utc: int
    end_utc: int           # exclusive


@dataclass
class WageBreakdown:
    # hours
    weekday_hours: float = 0.0
    weekday_night_hours: float = 0.0  # only 22:00-23:00 Mon-Fri
    saturday_hours: float = 0.0
    sunday_hours: float = 0.0

    # money
    base_rate: float = 0.0
    gross_total: float = 0.0


def _hourly_wage() -> float:
    v = os.getenv("HOURLY_WAGE", "").strip()
    if not v:
        raise RuntimeError("HOURLY_WAGE not found in .env")
    return float(v)


def week_range_containing_date(local_date_str: str, tz: str) -> WeekRange:
    local_tz = ZoneInfo(tz)
    y, m, d = map(int, local_date_str.split("-"))
    dt = datetime(y, m, d, 12, 0, tzinfo=local_tz)  # noon, avoid DST edge cases
    monday = (dt.date() - timedelta(days=dt.weekday()))  # Mon
    sunday = monday + timedelta(days=6)
    start_local = datetime(monday.year, monday.month, monday.day, 0, 0, tzinfo=local_tz)
    end_local = start_local + timedelta(days=7)

    return WeekRange(
        week_start_local=monday.isoformat(),
        week_end_local=sunday.isoformat(),
        start_utc=int(start_local.astimezone(timezone.utc).timestamp()),
        end_utc=int(end_local.astimezone(timezone.utc).timestamp()),
    )


def most_recent_complete_week(tz: str) -> WeekRange:
    local_tz = ZoneInfo(tz)
    today = datetime.now(local_tz).date()
    # most recent completed week is the week that ended last Sunday
    last_sunday = today - timedelta(days=(today.weekday() + 1))  # if today Mon(0)->yesterday, Tue->two days ago... Sun(6)->today-7
    return week_range_containing_date(last_sunday.isoformat(), tz)


def _clamp(a: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, a))


def _round_to_half_hour_local(dt_local: datetime) -> datetime:
    """
    Round to nearest 30 minutes using rule:
    - within each half-hour block, if minutes from boundary < 15 -> down; else -> up
    Example: 10:35 -> 10:30; 21:45 -> 22:00; 22:10 -> 22:00
    """
    minute = dt_local.minute
    second = dt_local.second
    micro = dt_local.microsecond

    # remove seconds first (treat as minutes)
    dt0 = dt_local.replace(second=0, microsecond=0)

    # boundary: 0 or 30
    base_min = 0 if dt0.minute < 30 else 30
    base = dt0.replace(minute=base_min)
    delta_min = (dt0 - base).seconds // 60  # 0..29

    if delta_min < 15:
        return base
    else:
        return base + timedelta(minutes=30)


def _subtract_intervals(base: Tuple[int, int], cuts: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Subtract cut intervals from base interval, all in UTC seconds, return remaining intervals."""
    s, e = base
    remain = [(s, e)]
    for cs, ce in cuts:
        new_remain = []
        for rs, re in remain:
            if ce <= rs or cs >= re:
                new_remain.append((rs, re))
                continue
            if cs > rs:
                new_remain.append((rs, cs))
            if ce < re:
                new_remain.append((ce, re))
        remain = new_remain
    return [(a, b) for (a, b) in remain if b > a]


def _iter_half_hour_blocks(local_start: datetime, local_end: datetime) -> Iterable[datetime]:
    """Yield block start times (local) every 30 min in [start, end)."""
    cur = local_start
    while cur < local_end:
        yield cur
        cur += timedelta(minutes=30)


def compute_week_wage(
    db_path: Path,
    telegram_user_id: int,
    week: WeekRange,
    tz: str,
) -> WageBreakdown:
    rate = _hourly_wage()
    local_tz = ZoneInfo(tz)

    sessions = fetch_work_sessions(db_path, telegram_user_id, week.start_utc, week.end_utc)
    breaks = fetch_breaks_for_sessions(db_path, [s.session_id for s in sessions])

    breaks_by_session: Dict[int, List[Tuple[int, int]]] = {}
    for b in breaks:
        breaks_by_session.setdefault(b.session_id, []).append((b.start_ts, b.end_ts))

    bd = WageBreakdown(base_rate=rate)

    for s in sessions:
        # clamp session to week
        s_start = _clamp(s.start_ts, week.start_utc, week.end_utc)
        s_end = _clamp(s.end_ts, week.start_utc, week.end_utc)
        if s_end <= s_start:
            continue

        # subtract breaks (also clamped)
        cuts = []
        for bs, be in breaks_by_session.get(s.session_id, []):
            bs2 = _clamp(bs, week.start_utc, week.end_utc)
            be2 = _clamp(be, week.start_utc, week.end_utc)
            if be2 > bs2:
                cuts.append((bs2, be2))
        cuts.sort()

        work_intervals = _subtract_intervals((s_start, s_end), cuts)
        if not work_intervals:
            continue

        # For each work interval, convert to local and apply rounding on boundaries
        for ws, we in work_intervals:
            ls = datetime.fromtimestamp(ws, tz=timezone.utc).astimezone(local_tz)
            le = datetime.fromtimestamp(we, tz=timezone.utc).astimezone(local_tz)

            ls_r = _round_to_half_hour_local(ls)
            le_r = _round_to_half_hour_local(le)

            if le_r <= ls_r:
                continue

            # iterate 30-min blocks
            for bstart in _iter_half_hour_blocks(ls_r, le_r):
                bend = bstart + timedelta(minutes=30)

                # classify by day (local)
                dow = bstart.weekday()  # Mon=0..Sun=6
                hours = 0.5

                if dow == 5:
                    bd.saturday_hours += hours
                    bd.gross_total += rate * hours * 1.25
                elif dow == 6:
                    bd.sunday_hours += hours
                    bd.gross_total += rate * hours * 1.5
                else:
                    # Mon-Fri base
                    bd.weekday_hours += hours
                    bd.gross_total += rate * hours

                    # night bonus only if block is within 22:00-23:00
                    if bstart.hour == 22:
                        bd.weekday_night_hours += hours
                        bd.gross_total += 2.75 * hours

    return bd


@dataclass(frozen=True)
class ImportedHours:
    weekday: float
    weekday_night: float
    saturday: float
    sunday: float


@dataclass(frozen=True)
class ImportedMoney:
    gross: float
    weekday: float
    weekday_night: float
    saturday: float
    sunday: float


def calc_imported_money(imported: ImportedHours) -> ImportedMoney:
    rate = _hourly_wage()
    w = imported.weekday * rate
    wn = imported.weekday_night * (rate + 2.75)
    sa = imported.saturday * rate * 1.25
    su = imported.sunday * rate * 1.5
    gross = w + wn + sa + su
    return ImportedMoney(gross=gross, weekday=w, weekday_night=wn, saturday=sa, sunday=su)