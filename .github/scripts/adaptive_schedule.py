"""Adaptive monthly issue & health check scheduler for SoundGrid GitHub Actions."""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Tuple


BASE_INTERVAL_DAYS = 30
MIN_INTERVAL_DAYS = 1
MAX_INTERVAL_DAYS = 365


def star_digits(stars: int) -> int:
    """Return decimal digit count (1 for 0..9, 2 for 10..99, 3 for 100..999, etc.)."""
    return len(str(max(1, int(stars))))


def compute_next_interval(prev_stars: int, curr_stars: int, current_interval_days: int) -> Tuple[int, str]:
    """Compute the next check interval in days based on Star growth rules.

    Rules:
    1. If star count crosses into a higher decimal digit (e.g. 10 -> 100, digit_diff >= 1):
       increase frequency by dividing interval by (digit_diff + 1) [so +1 digit => /2].
    2. Else if star delta is single-digit (< 10):
       decrease frequency x2 (interval * 2, capped at MAX_INTERVAL_DAYS).
    3. Else (delta >= 10 while staying in the same digit tier):
       gradually recover toward BASE_INTERVAL_DAYS (30 days).
    """
    delta = curr_stars - prev_stars
    digit_diff = star_digits(curr_stars) - star_digits(prev_stars)

    if digit_diff >= 1:
        divisor = digit_diff + 1
        new_interval = max(MIN_INTERVAL_DAYS, round(current_interval_days / divisor))
        reason = f"Stars crossed +{digit_diff} digit(s) ({prev_stars} -> {curr_stars}); interval /{divisor}"
        return new_interval, reason

    if delta < 10:
        new_interval = min(MAX_INTERVAL_DAYS, max(MIN_INTERVAL_DAYS, current_interval_days * 2))
        reason = f"Single-digit star change ({prev_stars} -> {curr_stars}, delta={delta}); interval x2"
        return new_interval, reason

    # Same digit tier with >= 10 new stars: gradually recover toward 30 days
    if current_interval_days == BASE_INTERVAL_DAYS:
        new_interval = BASE_INTERVAL_DAYS
    else:
        new_interval = round((current_interval_days + BASE_INTERVAL_DAYS) / 2)
    reason = f"Same digit tier ({prev_stars} -> {curr_stars}, delta={delta}); recovering toward {BASE_INTERVAL_DAYS}d"
    return new_interval, reason


def evaluate_schedule(state: Dict[str, Any], curr_stars: int, now_utc: datetime | None = None) -> Dict[str, Any]:
    """Determine whether a check is due now and compute the updated state."""
    now = now_utc or datetime.now(timezone.utc)
    if not state:
        # First initialization: run now, start at 30-day base interval
        next_at = now + timedelta(days=BASE_INTERVAL_DAYS)
        return {
            "should_run": True,
            "reason": "Initial monthly baseline run",
            "new_state": {
                "prev_stars": curr_stars,
                "interval_days": BASE_INTERVAL_DAYS,
                "last_check_at": now.isoformat(),
                "next_check_at": next_at.isoformat(),
            },
        }

    next_raw = state.get("next_check_at")
    due = True
    if isinstance(next_raw, str) and next_raw:
        try:
            next_dt = datetime.fromisoformat(next_raw)
            if next_dt.tzinfo is None:
                next_dt = next_dt.replace(tzinfo=timezone.utc)
            due = now >= next_dt
        except ValueError:
            due = True

    if not due:
        return {
            "should_run": False,
            "reason": f"Not due yet (next check at {next_raw})",
            "new_state": state,
        }

    prev_stars = int(state.get("prev_stars", curr_stars))
    curr_interval = int(state.get("interval_days", BASE_INTERVAL_DAYS))
    next_interval, reason = compute_next_interval(prev_stars, curr_stars, curr_interval)
    next_at = now + timedelta(days=next_interval)

    return {
        "should_run": True,
        "reason": reason,
        "new_state": {
            "prev_stars": curr_stars,
            "interval_days": next_interval,
            "last_check_at": now.isoformat(),
            "next_check_at": next_at.isoformat(),
        },
    }


if __name__ == "__main__":
    import os

    raw_state = os.environ.get("SSM_STATE_JSON", "").strip()
    state_obj = json.loads(raw_state) if raw_state else {}
    stars = int(os.environ.get("SSM_CURR_STARS", "0"))
    res = evaluate_schedule(state_obj, stars)
    print(json.dumps(res, ensure_ascii=False))
