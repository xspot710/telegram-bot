from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class UIStrings:
    welcome_title: str = "📌 生活追蹤機器人"
    welcome_hint: str = "請選擇你現在要開始記錄的項目："


def format_local_dt(ts_utc: int, tz: str, fmt: str) -> str:
    dt = datetime.fromtimestamp(ts_utc, tz=ZoneInfo("UTC")).astimezone(ZoneInfo(tz))
    return dt.strftime(fmt)