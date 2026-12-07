"""Confirmed NBA starters + position slots from NBA.com's live feed (starters appear ~30 min before
tip). Returns {team_abbr: [(normalized_name, slot)]} only for teams whose 5 starters are posted.
Never raises: any failure just means lineups stay 'projected'."""
import re
import unicodedata
import common as C

CDN = "https://cdn.nba.com/static/json/liveData"
NBA_HDR = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
           "Referer": "https://www.nba.com/", "Origin": "https://www.nba.com", "Accept": "application/json, text/plain, */*",
           "Accept-Language": "en-US,en;q=0.9"}
FIX = {"GS": "GSW", "NY": "NYK", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX"}


def nm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events"
_pos = {}


def espn_pos(ref):
    if ref not in _pos:
        try:
            j = C.get_json(ref.replace("http://", "https://"), retries=1, timeout=15)
            a = (j.get("abbreviation") or "").upper()
            _pos[ref] = a if a in ("PG", "SG", "SF", "PF", "C", "G", "F") else ""
        except Exception:
            _pos[ref] = ""
    return _pos[ref]


def key(b, cfn):
    """Key of this player in a team's confirmed map (ESPN id or normalized name)."""
    k = "id:" + str(b["id"])
    return k if k in cfn else nm(b["n"])


def fetch_espn(out):
    """Fallback/second source: ESPN core-API roster flags `starter` once lineups are set.
    Keys are ESPN player ids (not names)."""
    try:
        day = C.today_et().strftime("%Y%m%d")
        sb = C.get_json(f"{ESPN}/scoreboard?dates={day}", retries=2, timeout=20)
    except Exception as exc:
        print(f"lineups: espn scoreboard unavailable: {exc}")
        return
    for e in sb.get("events", []):
        if e["status"]["type"]["state"] == "post":
            continue
        for t in e["competitions"][0]["competitors"]:
            tri = FIX.get(t["team"]["abbreviation"], t["team"]["abbreviation"])
            if tri in out:
                continue
            try:
                r = C.get_json(f"{CORE}/{e['id']}/competitions/{e['id']}/competitors/{t['id']}/roster",
                               retries=1, timeout=20)
            except Exception:
                continue
            st = [x for x in r.get("entries", []) if x.get("starter")]
            if len(st) == 5:
                # ESPN's position is his listed roster position, not tonight's lineup slot, so no slot chip from here
                out[tri] = [("id:" + str(x["playerId"]), "") for x in st]


def fetch():
    out = {}
    try:
        sb = C.get_json(f"{CDN}/scoreboard/todaysScoreboard_00.json", retries=2, timeout=20, headers=NBA_HDR)
    except Exception as exc:
        print(f"lineups: scoreboard unavailable: {exc}")
        sb = {}
    for g in sb.get("scoreboard", {}).get("games", []):
        if g.get("gameStatus") == 3:        # final
            continue
        try:
            box = C.get_json(f"{CDN}/boxscore/boxscore_{g['gameId']}.json", retries=1, timeout=20, headers=NBA_HDR)["game"]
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
    n1 = len(out)
    fetch_espn(out)
    print(f"lineups: confirmed starters for {len(out)} teams (NBA.com {n1}, ESPN {len(out) - n1})")
    return out
