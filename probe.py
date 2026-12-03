#!/usr/bin/env python3
"""Probe: saves raw NBA / NHL feed responses into ./data/samples so the real
formats can be inspected. Run:  python3 probe.py
Standard library only. Safe to re-run. Nothing is sent anywhere."""
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data", "samples")
os.makedirs(OUT, exist_ok=True)
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
NHL = "https://api-web.nhle.com/v1"
results = []


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def save(name, url):
    try:
        data = get(url)
        with open(os.path.join(OUT, name + ".json"), "w") as f:
            json.dump(data, f)
        results.append((name, "OK", len(json.dumps(data)) // 1024))
        return data
    except Exception as exc:
        results.append((name, f"FAIL {exc}", 0))
        return None


today = datetime.now()
yday = (today - timedelta(days=1)).strftime("%Y%m%d")
tday = today.strftime("%Y%m%d")

# ---------------- NBA via ESPN ----------------
sb = save("nba_scoreboard_today", f"{ESPN}/basketball/nba/scoreboard?dates={tday}")
past = save("nba_scoreboard_yday", f"{ESPN}/basketball/nba/scoreboard?dates={yday}")
if past:
    done = [e for e in past.get("events", []) if e["status"]["type"]["state"] == "post"]
    if done:
        save("nba_summary", f"{ESPN}/basketball/nba/summary?event={done[0]['id']}")
save("nba_injuries", f"{ESPN}/basketball/nba/injuries")
save("nba_teams", f"{ESPN}/basketball/nba/teams")
save("nba_roster_BOS", f"{ESPN}/basketball/nba/teams/2/roster")

# ---------------- NHL via ESPN (odds, injuries) + official API ----------------
save("nhl_scoreboard_today", f"{ESPN}/hockey/nhl/scoreboard?dates={tday}")
save("nhl_injuries", f"{ESPN}/hockey/nhl/injuries")
sched = save("nhl_schedule_yday", f"{NHL}/schedule/{(today - timedelta(days=1)).strftime('%Y-%m-%d')}")
save("nhl_standings", f"{NHL}/standings/now")
if sched:
    gid = None
    for wk in sched.get("gameWeek", []):
        for g in wk.get("games", []):
            if g.get("gameState") in ("OFF", "FINAL") and gid is None:
                gid = g["id"]
    if gid:
        save("nhl_boxscore", f"{NHL}/gamecenter/{gid}/boxscore")
save("nhl_club_schedule_TOR", f"{NHL}/club-schedule-season/TOR/now")
save("nhl_roster_TOR", f"{NHL}/roster/TOR/current")

print("\nprobe results:")
for name, status, kb in results:
    print(f"  {name:28s} {status}  {kb} KB" if status == "OK" else f"  {name:28s} {status}")
print(f"\nsaved into {OUT}")
sys.exit(0)
