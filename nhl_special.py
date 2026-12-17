"""NHL goalie and special-teams numbers from the NHL stats API, ranked here (one source of truth).

Rank rule everywhere: the LAST rank (n) is the best target, rank 1 the toughest (same colour scale as the defence ranks).
"""
import json
import os
import sys
import unicodedata
import re

import common as C

STATS = "https://api.nhle.com/stats/rest/en"
NHL = "https://api-web.nhle.com/v1"
MIN_STARTS = 5
HDR = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
       "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
       "Origin": "https://www.nhl.com", "Referer": "https://www.nhl.com/"}
ERR = []


def nm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", s)


def season_id(today):
    y = today.year if today.month >= 8 else today.year - 1
    return f"{y}{y + 1}"


def _get(path, sid, name):
    url = (f"{STATS}/{path}?isAggregate=false&isGame=false&limit=-1"
           f"&cayenneExp=seasonId={sid}%20and%20gameTypeId=2")
    data = C.get_json(url, retries=4, timeout=40, headers=HDR)
    try:                                   # one raw copy so field names can be checked later
        C.cache_write(data, "samples", f"nhl_stats_{name}.json")
    except Exception:
        pass
    return data.get("data") or []


def _num(r, *keys):
    for k in keys:
        v = r.get(k)
        if isinstance(v, (int, float)):
            return float(v)
    return None


def rank_by(vals, high_is_target):
    """vals {key: number} -> ({key: rank}, n). Last rank = best target."""
    items = sorted(((v, k) for k, v in vals.items() if v is not None), reverse=not high_is_target)
    # high_is_target: ascending, so the biggest value gets the last rank
    ranks = {k: i + 1 for i, (_, k) in enumerate(items)}
    return ranks, len(items)


def pct(v):
    """0.915 or 91.5 -> 0.915"""
    return None if v is None else (v / 100 if v > 1.5 else v)


LAST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples", "nhl_special_last.json")


def fetch(today):
    """Fresh numbers when the NHL stats feed answers; otherwise the last good copy (saved in samples/)."""
    out = _fetch(today)
    try:                                  # always leave a note of what happened, so a failure can be read from the repo
        os.makedirs(os.path.dirname(LAST), exist_ok=True)
        with open(os.path.join(os.path.dirname(LAST), "nhl_special_status.json"), "w") as f:
            json.dump({"day": today.strftime("%Y-%m-%d"), "goalies": len(out["goalies"]), "teams": len(out["teams"]), "errors": ERR}, f, indent=1)
    except Exception:
        pass
    if out["goalies"] and out["teams"]:
        try:
            os.makedirs(os.path.dirname(LAST), exist_ok=True)
            with open(LAST, "w") as f:
                json.dump({"season": season_id(today), "day": today.strftime("%Y-%m-%d"), "out": out}, f, separators=(",", ":"))
        except Exception:
            pass
        return out
    try:
        with open(LAST) as f:
            old = json.load(f)
        if old.get("season") == season_id(today):
            o = old["out"]
            for k in ("goalies", "teams"):
                if not out[k]:
                    out[k] = o[k]
            out["gn"], out["tn"] = o["gn"], o["tn"]
            out["stale"] = old.get("day")
            print(f"warning: NHL stats feed failed; using the copy from {old.get('day')}", file=sys.stderr)
    except Exception:
        pass
    return out


def pp_score(own, opp, tn):
    """0-100: how good tonight's power play looks for `own` (higher = better), from four ranks."""
    parts = [own.get("ppr"), own.get("ppor"), opp.get("giver"), opp.get("pkr")]
    parts = [(r - 1) / max(tn - 1, 1) for r in parts if r is not None]
    return round(100 * sum(parts) / len(parts)) if parts else None


def _fetch(today):
    sid = season_id(today)
    out = {"goalies": {}, "teams": {}, "gn": 0, "tn": 0}
    try:
        stand = C.get_json(f"{NHL}/standings/now", retries=4, headers=HDR)
        by_name = {nm(r["teamName"]["default"]): r["teamAbbrev"]["default"] for r in stand["standings"]}
    except Exception as exc:
        ERR.append(f"standings: {exc}"); print(f"warning: NHL special teams skipped ({exc})", file=sys.stderr)
        return out
    try:
        rows = _get("goalie/summary", sid, "goalie")
        g = {}
        for r in rows:
            gp = _num(r, "gamesPlayed") or 0
            gs = _num(r, "gamesStarted") or gp
            sv, saves = pct(_num(r, "savePct")), _num(r, "saves")
            if gs < MIN_STARTS or sv is None or saves is None:
                continue
            g[nm(r.get("goalieFullName", ""))] = {"sv": sv, "spg": saves / gp, "gs": int(gs)}
        svr, n = rank_by({k: -v["sv"] for k, v in g.items()}, True)       # lowest sv% = last rank = target
        spr, _ = rank_by({k: v["spg"] for k, v in g.items()}, True)       # most saves/game = last rank = target
        for k, v in g.items():
            v.update({"svr": svr[k], "spr": spr[k], "n": n, "sv": round(v["sv"], 3), "spg": round(v["spg"], 1)})
        out["goalies"], out["gn"] = g, n
    except Exception as exc:
        ERR.append(f"goalies: {exc}"); print(f"warning: NHL goalie stats skipped ({exc})", file=sys.stderr)
    try:
        pk = {by_name.get(nm(r.get("teamFullName", ""))): r for r in _get("team/penaltykill", sid, "pk")}
        pp = {by_name.get(nm(r.get("teamFullName", ""))): r for r in _get("team/powerplay", sid, "pp")}
        t = {}
        for ab in set(pk) | set(pp):
            if not ab:
                continue
            a, b = pk.get(ab, {}), pp.get(ab, {})
            gp = _num(a, "gamesPlayed") or _num(b, "gamesPlayed") or 0
            if not gp:
                continue
            sh = _num(a, "timesShorthanded", "timesShortHanded")
            ppo = _num(b, "ppOpportunities", "powerPlayOpportunities")
            t[ab] = {"give": None if sh is None else sh / gp,           # power plays this team hands the opponent
                     "pk": pct(_num(a, "penaltyKillPct", "pkPct")),
                     "pp": pct(_num(b, "powerPlayPct", "ppPct")),
                     "ppo": None if ppo is None else ppo / gp}          # power plays this team earns
        ranks = {}
        for k, hi in (("give", True), ("ppo", True), ("pp", True)):
            ranks[k], _ = rank_by({a: v[k] for a, v in t.items()}, hi)
        ranks["pk"], _ = rank_by({a: -v["pk"] for a, v in t.items() if v["pk"] is not None}, True)   # worst PK = last
        for a, v in t.items():
            for k in ("give", "ppo", "pp", "pk"):
                v[k + "r"] = ranks[k].get(a)
            v["give"] = None if v["give"] is None else round(v["give"], 1)
            v["ppo"] = None if v["ppo"] is None else round(v["ppo"], 1)
            v["pk"] = None if v["pk"] is None else round(100 * v["pk"], 1)
            v["pp"] = None if v["pp"] is None else round(100 * v["pp"], 1)
        out["teams"], out["tn"] = t, len(t)
    except Exception as exc:
        ERR.append(f"teams: {exc}"); print(f"warning: NHL special-teams stats skipped ({exc})", file=sys.stderr)
    return out
