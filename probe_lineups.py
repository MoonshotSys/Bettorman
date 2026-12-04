#!/usr/bin/env python3
"""Pregame lineup probe (temporary). In the ~100 minutes before an NBA tip-off, saves ESPN's raw
game summary into ./samples so the real pregame format (starters, lineups) can be inspected.
Keeps at most 2 samples per day. Never fails the build."""
import json
import os
import sys
from datetime import datetime, timezone

import common as C

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
OUT = os.path.join(C.HERE, "samples")


def main():
    day = C.today_et().strftime("%Y%m%d")
    sb = C.get_json(f"{ESPN}/scoreboard?dates={day}")
    now = datetime.now(timezone.utc)
    os.makedirs(OUT, exist_ok=True)
    saved = len([f for f in os.listdir(OUT) if f.startswith(f"nba_pregame_{day}")])
    for e in sb.get("events", []):
        mins = (C.parse_utc(e["date"]) - now).total_seconds() / 60
        if e["status"]["type"]["state"] != "pre" or not (0 <= mins <= 100) or saved >= 2:
            continue
        fn = os.path.join(OUT, f"nba_pregame_{day}_{e['id']}.json")
        if os.path.exists(fn):
            continue
        summ = C.get_json(f"{ESPN}/summary?event={e['id']}")
        with open(fn, "w") as f:
            json.dump({"minutes_to_tip": round(mins), "captured": now.isoformat(), "summary": summ}, f)
        saved += 1
        print("saved", fn)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"lineup probe skipped: {exc}", file=sys.stderr)
