#!/usr/bin/env python3
"""Pregame lineup probe (temporary). Before an NBA tip-off, saves raw lineup-related data into
./samples so the real pregame format (who is listed as a starter) can be inspected:
  - ESPN game summary (boxscore part), ESPN core-API roster per team (has a starter flag once set),
  - NBA.com live boxscore + today's scoreboard (confirmed starters ~30 min before tip).
One snapshot per game per time band (<=70, <=40, <=15 min before tip). Never fails the build."""
import json
import os
import sys
from datetime import datetime, timezone

import common as C

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events"
NBA_CDN = "https://cdn.nba.com/static/json/liveData"
from lineups import NBA_HDR
OUT = os.path.join(C.HERE, "samples")
BANDS = (15, 40, 70)


def band(mins):
    for b in BANDS:
        if mins <= b:
            return b
    return None


def grab(label, fn):
    try:
        return fn()
    except Exception as exc:
        return {"error": str(exc)[:200], "label": label}


def main():
    day = C.today_et().strftime("%Y%m%d")
    sb = C.get_json(f"{ESPN}/scoreboard?dates={day}")
    now = datetime.now(timezone.utc)
    os.makedirs(OUT, exist_ok=True)
    nba_sb = None
    for e in sb.get("events", []):
        mins = (C.parse_utc(e["date"]) - now).total_seconds() / 60
        b = band(mins)
        if e["status"]["type"]["state"] != "pre" or mins < 0 or b is None:
            continue
        fn = os.path.join(OUT, f"nba_lineup_{day}_{e['id']}_m{b}.json")
        if os.path.exists(fn):
            continue
        comp = e["competitions"][0]
        summ = grab("summary", lambda: C.get_json(f"{ESPN}/summary?event={e['id']}", retries=2))
        core = {}
        for t in comp["competitors"]:
            core[t["team"]["abbreviation"]] = grab(
                "core", lambda: C.get_json(f"{CORE}/{e['id']}/competitions/{e['id']}/competitors/{t['id']}/roster", retries=2))
        if nba_sb is None:
            nba_sb = grab("nba scoreboard", lambda: C.get_json(f"{NBA_CDN}/scoreboard/todaysScoreboard_00.json", retries=2, headers=NBA_HDR))
        nba_box = {}
        for g in (nba_sb or {}).get("scoreboard", {}).get("games", []):
            tri = {g["homeTeam"]["teamTricode"], g["awayTeam"]["teamTricode"]}
            if tri == {t["team"]["abbreviation"] for t in comp["competitors"]}:
                nba_box = grab("nba box", lambda: C.get_json(f"{NBA_CDN}/boxscore/boxscore_{g['gameId']}.json", retries=2, headers=NBA_HDR))
        posmap = {i: grab("pos", lambda i=i: C.get_json(
            f"https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/positions/{i}", retries=1))
            for i in range(1, 13)} if b == 70 else {}
        rw = None
        if b == 40:     # one look at a public lineups page that lists PG/SG/SF/PF/C per team
            try:
                import urllib.request
                rq = urllib.request.Request("https://www.rotowire.com/basketball/nba-lineups.php", headers=NBA_HDR)
                rw = urllib.request.urlopen(rq, timeout=25).read().decode("utf-8", "ignore")[:600000]
            except Exception as exc:
                rw = f"error: {exc}"
        data = {"rotowire_html": rw, "espn_position_ids": {k: (v.get("abbreviation"), v.get("displayName")) if isinstance(v, dict) else v
                                      for k, v in posmap.items()},
                "minutes_to_tip": round(mins), "captured": now.isoformat(),
                "espn_boxscore": (summ or {}).get("boxscore"), "espn_header": (summ or {}).get("header"),
                "espn_core_roster": core, "nba_cdn_boxscore": nba_box,
                "nba_cdn_scoreboard_note": (nba_sb if isinstance(nba_sb, dict) and "error" in nba_sb else
                                            f"games: {len((nba_sb or {}).get('scoreboard', {}).get('games', []))}")}
        with open(fn, "w") as f:
            json.dump(data, f)
        print("saved", fn)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"lineup probe skipped: {exc}", file=sys.stderr)
