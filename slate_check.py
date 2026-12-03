#!/usr/bin/env python3
"""Slate check: NFL week + today's NBA / NHL games with total, moneylines,
records, and whether the two teams already played this season.
Run: python3 slate_check.py   (optional date: python3 slate_check.py 20261202)
Standard library only. Source: ESPN's public scoreboard feed (unofficial).
Uses one request per day (ESPN rejects date ranges).
"""
import json
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

SPORTS = {
    "NFL": ("football/nfl", "0901"),
    "NBA": ("basketball/nba", "1001"),
    "NHL": ("hockey/nhl", "1001"),
}
BASE = "https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard"


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{exc} for {url}") from None


def ml(side_odds, fallback):
    if isinstance(side_odds, dict) and side_odds.get("moneyLine") is not None:
        return side_odds["moneyLine"]
    return fallback


def parse_game(ev):
    comp = ev["competitions"][0]
    teams = {c["homeAway"]: c for c in comp["competitors"]}
    home, away = teams.get("home"), teams.get("away")
    if not home or not away:
        return None
    odds = (comp.get("odds") or [{}])[0]
    nested = odds.get("moneyline", {}) if isinstance(odds.get("moneyline"), dict) else {}

    def nested_ml(side):
        try:
            return nested[side]["close"]["odds"]
        except (KeyError, TypeError):
            return None

    def record(c):
        for r in c.get("records", []):
            if r.get("type") == "total" or r.get("name") == "overall":
                return r.get("summary")
        return (c.get("records") or [{}])[0].get("summary")

    return {
        "id": ev["id"],
        "date": ev.get("date"),
        "status": ev.get("status", {}).get("type", {}).get("state"),
        "home": home["team"]["abbreviation"],
        "away": away["team"]["abbreviation"],
        "home_rec": record(home),
        "away_rec": record(away),
        "total": odds.get("overUnder"),
        "spread": odds.get("details"),
        "home_ml": ml(odds.get("homeTeamOdds"), nested_ml("home")),
        "away_ml": ml(odds.get("awayTeamOdds"), nested_ml("away")),
    }


def day_games(path, d):
    url = BASE.format(path=path) + f"?dates={d:%Y%m%d}"
    return [g for g in (parse_game(e) for e in get(url).get("events", [])) if g]


def games_between(path, first, last):
    """All games from first..last inclusive, one request per day, in parallel."""
    days, cur = [], first
    while cur <= last:
        days.append(cur)
        cur += timedelta(days=1)
    errors = []

    def one(d):
        try:
            return day_games(path, d)
        except Exception as exc:
            errors.append(str(exc))
            return []

    out, seen = [], set()
    with ThreadPoolExecutor(max_workers=8) as ex:
        for res in ex.map(one, days):
            for g in res:
                if g["id"] not in seen:
                    seen.add(g["id"])
                    out.append(g)
    if errors:
        print(f"  note: {len(errors)} of {len(days)} day lookups failed, e.g. {errors[0]}")
    return out


def season_games(path, start_mmdd, day):
    year = day.year if day.strftime("%m%d") >= start_mmdd else day.year - 1
    first = datetime.strptime(f"{year}{start_mmdd}", "%Y%m%d")
    return games_between(path, first, day)


def nfl_week_window(day):
    """Wed-Tue football week. On a Tuesday, show the upcoming week."""
    if day.weekday() == 1:
        start = day + timedelta(days=1)
    else:
        start = day - timedelta(days=(day.weekday() - 2) % 7)
    return start, start + timedelta(days=6)


def local_time(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except Exception:
        return None


def show(g, past):
    met = [p for p in past if {p["home"], p["away"]} == {g["home"], g["away"]}
           and p["status"] == "post" and p["id"] != g["id"]]
    met_txt = f"played {len(met)}x already" if met else "first meeting"
    print(f"  {g['away']} ({g['away_rec']}) @ {g['home']} ({g['home_rec']})"
          f" | total {g['total']} | ML {g['away_ml']}/{g['home_ml']}"
          f" | {met_txt}")


def main():
    if len(sys.argv) > 1:
        day = datetime.strptime(sys.argv[1], "%Y%m%d")
    else:
        day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    for sport, (path, start) in SPORTS.items():
        try:
            if sport == "NFL":
                w_start, w_end = nfl_week_window(day)
                print(f"\n=== NFL week: {w_start:%a %b %d} - {w_end:%a %b %d} ===")
                games = games_between(path, w_start, w_end)
                past = season_games(path, start, w_start - timedelta(days=1))
            else:
                print(f"\n=== {sport} ({day:%a %b %d}) ===")
                games = day_games(path, day)
                past = season_games(path, start, day - timedelta(days=1)) if games else []
        except Exception as exc:
            print(f"  FAILED: {exc}")
            continue
        if not games:
            print("  no games / off day")
            continue
        games.sort(key=lambda g: g["date"] or "")
        last_label = None
        for g in games:
            t = local_time(g["date"])
            label = t.strftime("%a %b %d") if t else "?"
            if sport == "NFL" and label != last_label:
                print(f" {label}")
                last_label = label
            if t and sport == "NFL":
                print(f"  {t:%I:%M %p}", end="")
            show(g, past)


if __name__ == "__main__":
    main()
