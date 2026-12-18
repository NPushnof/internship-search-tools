#!/usr/bin/env python3
"""Usage pacing. Usage: pace.py <used_pct> [--write [FILE]]
used_pct = percent of the weekly usage limit already used.
The week resets on --reset-day at --reset-time (default Wednesday 00:11).
Goal: land near --goal (default 95%) at reset without running out early.
Modes: WIDEN (>= --tol pts under straight-line pace) | ON | TRIM (>= --tol pts over)
       | HOLD (>= --hold pct used before the last 12% of the week).
Prints one line; --write saves it to FILE (default usage-mode.md)."""
import sys, argparse, datetime as dt, zoneinfo, pathlib

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("used_pct", type=float)
    p.add_argument("--write", nargs="?", const="usage-mode.md", default=None, metavar="FILE")
    p.add_argument("--goal", type=float, default=95.0)
    p.add_argument("--tol", type=float, default=10.0)
    p.add_argument("--hold", type=float, default=88.0)
    p.add_argument("--reset-day", choices=DAYS, default="wed")
    p.add_argument("--reset-time", default="00:11", help="HH:MM, local time")
    p.add_argument("--tz", default="America/Los_Angeles")
    a = p.parse_args()
    TZ = zoneinfo.ZoneInfo(a.tz)
    hh, mm = map(int, a.reset_time.split(":"))
    now = dt.datetime.now(TZ)
    reset = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    reset += dt.timedelta(days=(DAYS.index(a.reset_day) - reset.weekday()) % 7)
    if reset <= now: reset += dt.timedelta(days=7)
    start = reset - dt.timedelta(days=7)
    frac = (now - start) / (reset - start); left = (reset - now).total_seconds() / 86400
    target = a.goal * frac; delta = a.used_pct - target
    mode = "HOLD" if a.used_pct >= a.hold and frac < 0.88 else "TRIM" if delta >= a.tol else "WIDEN" if delta <= -a.tol else "ON"
    budget = max(a.goal - a.used_pct, 0) / max(left, 0.05)
    tzname = now.tzname()
    line = f"MODE {mode} used {a.used_pct:.1f}% pace {target:.1f}% delta {delta:+.1f} budget/day {budget:.1f}% left {left:.1f}d reset {reset:%a %-m/%-d %H:%M} {tzname} asof {now:%-m/%-d %H:%M}"
    print(line)
    if a.write: pathlib.Path(a.write).write_text(line + "\n")

if __name__ == "__main__":
    main()
