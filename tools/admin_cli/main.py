from __future__ import annotations

import argparse
import csv
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.table import Table
from zoneinfo import ZoneInfo

console = Console()

DEFAULT_DB = Path(r"data\app.db")
DEFAULT_TZ = "Australia/Melbourne"


def get_conn(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"DB not found: {db_path}")
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def fmt_ts(ts: Optional[int], tz: str = DEFAULT_TZ) -> str:
    if ts is None:
        return "-"
    dt = datetime.fromtimestamp(int(ts), tz=timezone.utc).astimezone(ZoneInfo(tz))
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def parse_local_dt_to_utc_ts(dt_str: str, tz: str = DEFAULT_TZ) -> int:
    """
    Accept:
      - 'YYYY-MM-DD HH:MM'
      - 'YYYY-MM-DD HH:MM:SS'
      - ISO like 'YYYY-MM-DDTHH:MM:SS+11:00'
    Treat naive as local tz.
    """
    s = dt_str.strip()
    if "T" in s:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo(tz))
    else:
        if len(s) == 16:
            dt = datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(tz))
        else:
            dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo(tz))
    return int(dt.astimezone(timezone.utc).timestamp())


def table_from_rows(title: str, rows: list[sqlite3.Row], max_width: int = 60) -> Table:
    t = Table(title=title)
    if not rows:
        t.add_column("result")
        t.add_row("(no rows)")
        return t
    cols = list(rows[0].keys())
    for c in cols:
        t.add_column(str(c))
    for r in rows:
        vals = []
        for c in cols:
            v = r[c]
            s = "" if v is None else str(v)
            if len(s) > max_width:
                s = s[: max_width - 1] + "…"
            vals.append(s)
        t.add_row(*vals)
    return t


# ---------------- Commands ----------------

def cmd_info(db: Path) -> None:
    conn = get_conn(db)
    try:
        v = conn.execute("select sqlite_version() as v").fetchone()
        console.print(f"[bold]DB:[/bold] {db}")
        console.print(f"[bold]SQLite:[/bold] {v['v']}")
    finally:
        conn.close()


def cmd_tables(db: Path) -> None:
    conn = get_conn(db)
    try:
        rows = conn.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') ORDER BY type, name"
        ).fetchall()
        console.print(table_from_rows("Tables / Views", rows))
    finally:
        conn.close()


def cmd_schema(db: Path, table: str) -> None:
    conn = get_conn(db)
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        console.print(table_from_rows(f"Schema: {table}", rows))
    finally:
        conn.close()


def cmd_sessions(db: Path, user: Optional[int], status: Optional[str], n: int, tz: str) -> None:
    conn = get_conn(db)
    try:
        sql = """
        SELECT id, telegram_user_id, activity_type_id, status, start_ts, end_ts, note, updated_at_ts
        FROM sessions
        """
        conds = []
        params: list[object] = []
        if user is not None:
            conds.append("telegram_user_id=?")
            params.append(user)
        if status is not None:
            conds.append("status=?")
            params.append(status)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY start_ts DESC LIMIT ?"
        params.append(n)

        rows = conn.execute(sql, tuple(params)).fetchall()

        t = Table(title=f"Sessions (n={len(rows)})")
        t.add_column("id", style="cyan")
        t.add_column("user")
        t.add_column("activity")
        t.add_column("status")
        t.add_column("start")
        t.add_column("end")
        t.add_column("note")
        t.add_column("updated")
        for r in rows:
            t.add_row(
                str(r["id"]),
                str(r["telegram_user_id"]),
                str(r["activity_type_id"]),
                str(r["status"]),
                fmt_ts(r["start_ts"], tz),
                fmt_ts(r["end_ts"], tz),
                (r["note"] or "")[:40],
                fmt_ts(r["updated_at_ts"], tz),
            )
        console.print(t)
    finally:
        conn.close()


def cmd_session_update(
    db: Path,
    id: int,
    start_local: Optional[str],
    end_local: Optional[str],
    status: Optional[str],
    note: Optional[str],
    tz: str,
    apply: bool,
) -> None:
    conn = get_conn(db)
    try:
        before = conn.execute("SELECT * FROM sessions WHERE id=?", (id,)).fetchone()
        if not before:
            console.print(f"[red]Session not found: {id}[/red]")
            raise SystemExit(1)

        console.print(table_from_rows("Before", [before]))

        sets = []
        params: list[object] = []
        now_ts = int(datetime.now(timezone.utc).timestamp())

        if start_local is not None:
            sets.append("start_ts=?")
            params.append(parse_local_dt_to_utc_ts(start_local, tz))
        if end_local is not None:
            if end_local.lower() in ("null", "none", "-"):
                sets.append("end_ts=NULL")
            else:
                sets.append("end_ts=?")
                params.append(parse_local_dt_to_utc_ts(end_local, tz))
        if status is not None:
            sets.append("status=?")
            params.append(status)
        if note is not None:
            sets.append("note=?")
            params.append(note)

        if not sets:
            console.print("[yellow]No fields to update.[/yellow]")
            return

        sets.append("updated_at_ts=?")
        params.append(now_ts)

        sql = f"UPDATE sessions SET {', '.join(sets)} WHERE id=?"
        params.append(id)

        console.print(f"[bold]SQL[/bold]: {sql}")
        console.print(f"[dim]params={params}[/dim]")

        if not apply:
            console.print("[green]Dry-run. Add --apply to commit.[/green]")
            return

        conn.execute(sql, tuple(params))
        conn.commit()

        after = conn.execute("SELECT * FROM sessions WHERE id=?", (id,)).fetchone()
        console.print(table_from_rows("After", [after]))
        console.print("[bold green]Updated.[/bold green]")
    finally:
        conn.close()


def cmd_export_sessions_csv(
    db: Path,
    out: Path,
    user: Optional[int],
    from_local: Optional[str],
    to_local: Optional[str],
    tz: str,
    limit: Optional[int],
) -> None:
    conn = get_conn(db)
    try:
        sql = "SELECT * FROM sessions"
        conds = []
        params: list[object] = []
        if user is not None:
            conds.append("telegram_user_id=?")
            params.append(user)
        if from_local is not None:
            conds.append("start_ts >= ?")
            params.append(parse_local_dt_to_utc_ts(from_local, tz))
        if to_local is not None:
            conds.append("start_ts < ?")
            params.append(parse_local_dt_to_utc_ts(to_local, tz))
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY start_ts DESC"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"

        rows = conn.execute(sql, tuple(params)).fetchall()
        if not rows:
            console.print("[yellow]No rows.[/yellow]")
            return

        out.parent.mkdir(parents=True, exist_ok=True)
        cols = list(rows[0].keys())
        extra = ["start_local", "end_local", "created_local", "updated_local"]

        with out.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols + extra)
            w.writeheader()
            for r in rows:
                d = {c: r[c] for c in cols}
                d["start_local"] = fmt_ts(r["start_ts"], tz)
                d["end_local"] = fmt_ts(r["end_ts"], tz)
                d["created_local"] = fmt_ts(r["created_at_ts"], tz)
                d["updated_local"] = fmt_ts(r["updated_at_ts"], tz)
                w.writerow(d)

        console.print(f"[bold green]Exported:[/bold green] {out} (rows={len(rows)})")
    finally:
        conn.close()


# ---------------- Main / argparse ----------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="admin_cli", description="Telegram bot DB admin tool (SQLite)")
    p.add_argument("--db", type=Path, default=DEFAULT_DB, help=r"DB path (default: data\app.db)")
    p.add_argument("--tz", type=str, default=DEFAULT_TZ, help="Display/parse timezone (default: Australia/Melbourne)")

    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info")
    sub.add_parser("tables")

    ps = sub.add_parser("schema")
    ps.add_argument("table", type=str)

    pl = sub.add_parser("sessions")
    pl.add_argument("--user", type=int, default=None)
    pl.add_argument("--status", type=str, default=None)
    pl.add_argument("--n", type=int, default=50)

    pu = sub.add_parser("session-update")
    pu.add_argument("id", type=int)
    pu.add_argument("--start-local", type=str, default=None, help="YYYY-MM-DD HH:MM (local time)")
    pu.add_argument("--end-local", type=str, default=None, help="YYYY-MM-DD HH:MM (local time) or 'null'")
    pu.add_argument("--status", type=str, default=None)
    pu.add_argument("--note", type=str, default=None)
    pu.add_argument("--apply", action="store_true", help="Actually commit changes (default: dry-run)")

    pe = sub.add_parser("export-sessions-csv")
    pe.add_argument("--out", type=Path, default=Path(r"exports\sessions.csv"))
    pe.add_argument("--user", type=int, default=None)
    pe.add_argument("--from-local", type=str, default=None)
    pe.add_argument("--to-local", type=str, default=None)
    pe.add_argument("--limit", type=int, default=None)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.cmd == "info":
        cmd_info(args.db)
    elif args.cmd == "tables":
        cmd_tables(args.db)
    elif args.cmd == "schema":
        cmd_schema(args.db, args.table)
    elif args.cmd == "sessions":
        cmd_sessions(args.db, args.user, args.status, args.n, args.tz)
    elif args.cmd == "session-update":
        cmd_session_update(
            args.db, args.id, args.start_local, args.end_local, args.status, args.note, args.tz, args.apply
        )
    elif args.cmd == "export-sessions-csv":
        cmd_export_sessions_csv(
            args.db, args.out, args.user, args.from_local, args.to_local, args.tz, args.limit
        )
    else:
        raise SystemExit(2)


if __name__ == "__main__":
    main()