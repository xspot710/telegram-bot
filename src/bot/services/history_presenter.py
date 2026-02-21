from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable

from ..services.summary_service import DaySummaryRow, RangeSummaryRow


def sec_to_hm(seconds: int) -> str:
    m = max(0, seconds) // 60
    h = m // 60
    mm = m % 60
    return f"{h}h {mm}m" if h > 0 else f"{mm}m"


def pct(part: int, total: int) -> str:
    if total <= 0:
        return "0%"
    return f"{(part / total) * 100:.0f}%"


def parse_date(s: str) -> str:
    # expects YYYY-MM-DD, raises ValueError if invalid
    y, m, d = map(int, s.split("-"))
    _ = date(y, m, d)
    return s


def parse_custom_range_input(text: str) -> tuple[str, str]:
    """
    Accept:
      - YYYY-MM-DD ~ YYYY-MM-DD
      - YYYY-MM-DD~YYYY-MM-DD
      - YYYY-MM-DD YYYY-MM-DD
    Return: (start_day_str, end_day_str) inclusive end (we'll handle inclusive in service)
    """
    s = (text or "").strip()
    if "~" in s:
        parts = [p.strip() for p in s.split("~", 1)]
    else:
        parts = s.split()
    if len(parts) != 2:
        raise ValueError("range format must contain 2 dates")
    start = parse_date(parts[0])
    end = parse_date(parts[1])
    if end < start:
        start, end = end, start
    return start, end


def iso_week_range_containing(day_str: str) -> tuple[str, str]:
    # returns (monday, sunday) as strings
    y, m, d = map(int, day_str.split("-"))
    dt = date(y, m, d)
    monday = dt - timedelta(days=dt.weekday())
    sunday = monday + timedelta(days=6)
    return monday.isoformat(), sunday.isoformat()


def month_range_containing(day_str: str) -> tuple[str, str]:
    # returns (first_day, last_day) as strings
    y, m, _ = map(int, day_str.split("-"))
    first = date(y, m, 1)
    if m == 12:
        next_first = date(y + 1, 1, 1)
    else:
        next_first = date(y, m + 1, 1)
    last = next_first - timedelta(days=1)
    return first.isoformat(), last.isoformat()


def render_range_summary(
    title: str,
    rows: list[RangeSummaryRow],
    label_of: callable,
    include_ratio: bool = True,
) -> str:
    lines: list[str] = [title]
    if not rows:
        lines.append("")
        lines.append("（沒有資料）")
        return "\n".join(lines)

    total = sum(r.seconds for r in rows)
    lines.append(f"總計：{sec_to_hm(total)}")
    if include_ratio:
        lines.append("")

    for r in rows:
        label = label_of(r.activity_type_id)
        if include_ratio:
            lines.append(f"- {label}: {sec_to_hm(r.seconds)}（{pct(r.seconds, total)}）")
        else:
            lines.append(f"- {label}: {sec_to_hm(r.seconds)}")

    return "\n".join(lines)


def render_daily_breakdown_7d(
    title: str,
    by_day: dict[str, list[DaySummaryRow]],
    label_of: callable,
    muscles_by_day: dict[str, list[str]],
    daily_records_by_day: dict[str, dict[str, str]],
) -> str:
    lines: list[str] = [title]
    if not by_day:
        lines.append("")
        lines.append("（沒有資料）")
        return "\n".join(lines)

    days_sorted = sorted(by_day.keys(), reverse=True)
    for day in days_sorted:
        lines.append("")
        lines.append(f"📅 {day}")

        rows = sorted(by_day[day], key=lambda r: r.seconds, reverse=True)
        # user-centric highlights
        # show Work / Fitness / DailyRecord first if present, then the rest
        def pick(activity_id: str) -> DaySummaryRow | None:
            for r in rows:
                if r.activity_type_id == activity_id:
                    return r
            return None

        work = pick("work")
        strength = pick("strength")
        cardio = pick("cardio")

        if work and work.seconds > 0:
            lines.append(f"• 上班（扣休息）：{sec_to_hm(work.seconds)}")

        fit_parts: list[str] = []
        if strength and strength.seconds > 0:
            mus = muscles_by_day.get(day) or []
            if mus:
                fit_parts.append(f"重訓 {sec_to_hm(strength.seconds)}（{'、'.join(mus)}）")
            else:
                fit_parts.append(f"重訓 {sec_to_hm(strength.seconds)}")
        if cardio and cardio.seconds > 0:
            fit_parts.append(f"有氧 {sec_to_hm(cardio.seconds)}")
        if fit_parts:
            lines.append("• 健身：" + " + ".join(fit_parts))

        # Daily records
        dr = daily_records_by_day.get(day) or {}
        if dr:
            # currently only retinol required; keep generic
            items = []
            for k, v in dr.items():
                if k == "retinol":
                    items.append(f"A醇：{'有用' if v == '1' else '沒用'}")
                else:
                    items.append(f"{k}：{v}")
            lines.append("• 日常記錄：" + "、".join(items))

        # full list (compact)
        for r in rows:
            if r.activity_type_id in ("work", "strength", "cardio"):
                continue
            label = label_of(r.activity_type_id)
            lines.append(f"  - {label}: {sec_to_hm(r.seconds)}")

    return "\n".join(lines)
