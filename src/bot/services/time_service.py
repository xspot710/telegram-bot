from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import re


@dataclass(frozen=True)
class TimeConfig:
    timezone: str
    ui_time_format: str


_TIME_HHMM = re.compile(r"^\s*(\d{1,2})\s*:\s*(\d{2})\s*$")
_TIME_FULL_1 = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2})\s*$")
_TIME_FULL_2 = re.compile(r"^\s*(\d{4})/(\d{2})/(\d{2})\s+(\d{1,2}):(\d{2})\s*$")


def utc_ts_now() -> int:
    # ✅ Never rely on tz database for UTC
    return int(datetime.now(timezone.utc).timestamp())


def utc_ts_to_local_str(ts_utc: int, tz: str, fmt: str) -> str:
    dt_utc = datetime.fromtimestamp(ts_utc, tz=timezone.utc)
    dt_local = dt_utc.astimezone(ZoneInfo(tz))
    return dt_local.strftime(fmt)


def parse_user_datetime_to_utc_ts(text: str, tz: str) -> int:
    """
    Accept:
      - HH:MM (assume today in local tz)
      - YYYY-MM-DD HH:MM
      - YYYY/MM/DD HH:MM
    Return: UTC epoch seconds (int)
    """
    s = (text or "").strip()
    local_tz = ZoneInfo(tz)

    m = _TIME_HHMM.match(s)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError("invalid time range")

        local_today = datetime.now(local_tz).date()
        local_dt = datetime(
            year=local_today.year,
            month=local_today.month,
            day=local_today.day,
            hour=hh,
            minute=mm,
            tzinfo=local_tz,
        )
        return int(local_dt.astimezone(timezone.utc).timestamp())

    m = _TIME_FULL_1.match(s) or _TIME_FULL_2.match(s)
    if m:
        yyyy = int(m.group(1))
        mo = int(m.group(2))
        dd = int(m.group(3))
        hh = int(m.group(4))
        mm = int(m.group(5))

        local_dt = datetime(yyyy, mo, dd, hh, mm, tzinfo=local_tz)
        return int(local_dt.astimezone(timezone.utc).timestamp())

    raise ValueError("Unrecognized datetime format")