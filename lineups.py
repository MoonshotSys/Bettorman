"""Confirmed NBA starters + position slots from NBA.com's live feed (starters appear ~30 min before
tip). Returns {team_abbr: [(normalized_name, slot)]} only for teams whose 5 starters are posted.
Never raises: any failure just means lineups stay 'projected'."""
import re
import unicodedata
import common as C

CDN = "https://cdn.nba.com/static/json/liveData"
FIX = {"GS": "GSW", "NY": "NYK", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX"}


def nm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


def fetch():
    out = {}
    try:
        sb = C.get_json(f"{CDN}/scoreboard/todaysScoreboard_00.json", retries=2, timeout=20)
    except Exception as exc:
        print(f"lineups: scoreboard unavailable: {exc}")
        return out
    for g in sb.get("scoreboard", {}).get("games", []):
        if g.get("gameStatus") == 3:        # final
            continue
        try:
            box = C.get_json(f"{CDN}/boxscore/boxscore_{g['gameId']}.json", retries=1, timeout=20)["game"]
        except Exception:
            continue                          # not posted yet
        for side in ("homeTeam", "awayTeam"):
            t = box.get(side, {})
            tri = FIX.get(t.get("teamTricode"), t.get("teamTricode"))
            st = [(nm(p.get("name") or (p.get("firstName", "") + p.get("familyName", ""))),
                   (p.get("position") or "").upper())
                  for p in t.get("players", []) if str(p.get("starter")) == "1"]
            if tri and len(st) == 5:
                out[tri] = st
    print(f"lineups: confirmed starters for {len(out)} teams")
    return out
