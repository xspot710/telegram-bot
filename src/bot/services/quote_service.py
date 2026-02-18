from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml


@dataclass(frozen=True)
class QuotePick:
    category: str
    text: str


def _quotes_path(root: Path) -> Path:
    return root / "config" / "quotes.yaml"


def quotes_enabled(settings: dict, category: str) -> bool:
    q = (settings or {}).get("quotes") or {}
    if not q.get("enabled", False):
        return False

    cats = q.get("categories") or {}
    # 若 categories 沒設，就視為全部開
    if not cats:
        return True
    return bool(cats.get(category, False))


def _load_quotes(root: Path) -> dict:
    p = _quotes_path(root)
    if not p.exists():
        return {"quotes": {}}

    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {"quotes": {}}

    if "quotes" not in data or not isinstance(data.get("quotes"), dict):
        data["quotes"] = {}
    return data


def pick_quote(root: Path, settings: dict, category: str) -> Optional[QuotePick]:
    """Pick a random quote (reusable). Does NOT remove from YAML."""
    if not quotes_enabled(settings, category):
        return None

    data = _load_quotes(root)
    pool = (data.get("quotes") or {}).get(category) or []
    pool = [str(x).strip() for x in pool if str(x).strip()]
    if not pool:
        return None
    text = random.choice(pool)
    return QuotePick(category=category, text=text)