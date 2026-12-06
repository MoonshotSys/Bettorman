#!/usr/bin/env python3
"""Build index.html: template.html + per-sport data -> one self-contained page.

  python3 build.py            build all sports that have data
  python3 build.py --week 13  force an NFL week

Every number shown on the page is computed here, once. The page only displays.
A sport with no data (or a failed fetch) emits null and shows "no data loaded".
"""
import csv
import glob
import json
import os
import shutil
import sys
import traceback
from datetime import datetime

import common as C
import nfl_stats as N
import nba_data
import nhl_data
import looks

HERE = os.path.dirname(os.path.abspath(__file__))
# how many players per position count as "major" if they are out
MAJOR = {"QB": 1, "RB": 3, "WR": 4, "TE": 2}
USAGE = {"QB": lambda p: p["att"], "RB": lambda p: p["car"] + p["tgt"],
         "WR": lambda p: p["tgt"], "TE": lambda p: p["tgt"]}


def r1(x):
    return round(x, 1)


def per_game(total, g):
    return r1(total / g) if g else 0.0


def load_injuries(week):
    """gsis_id -> (report_status, practice_status, injury) for the given week."""
    try:
        path = N.fetch(f"{N.REL}/injuries/injuries_{N.season_year()}.csv", f"injuries_{N.season_year()}.csv")
        out = {}
        for r in N.read_csv(path):
            if r["week"] == str(week) and r["gsis_id"]:
                out[r["gsis_id"]] = (r["report_status"], r["practice_status"],
                                     r["report_primary_injury"] or r["practice_primary_injury"])
        return out
    except Exception as exc:
        print(f"warning: injury report unavailable ({exc})", file=sys.stderr)
        return {}


ESPN_NFL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"
ESPN_MAP = {"out": "Out", "doubtful": "Doubtful", "questionable": "Questionable",
            "injured reserve": "IR", "reserve/injured": "IR", "physically unable to perform": "IR"}
ESPN_INJ = {}          # normalized name -> (status, note); fresher than the nflverse weekly file


def norm_name(s):
    import re, unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


def load_espn_injuries():
    """ESPN's live NFL injury list (game-day Out/Doubtful show up here long before nflverse)."""
    ESPN_INJ.clear()
    try:
        data = C.get_json(ESPN_NFL, retries=2, timeout=20)
        for t in data.get("injuries", []):
            for i in t.get("injuries", []):
                st = ESPN_MAP.get((i.get("status") or "").strip().lower())
                nm = norm_name((i.get("athlete") or {}).get("displayName", ""))
                if st and nm:
                    note = ((i.get("details") or {}).get("type") or i.get("shortComment") or "")[:60]
                    ESPN_INJ[nm] = (st, note)
        print(f"ESPN NFL injuries: {len(ESPN_INJ)} players with a status")
    except Exception as exc:
        print(f"warning: ESPN NFL injuries unavailable ({exc})", file=sys.stderr)


ROSTER_TEAM = {}
GONE = {"CUT", "RET", "EXE"}      # released / retired / exempt: not playing for his old team any more


def gone(p, roster):
    """True when the roster file says he was cut/retired, or now belongs to a different team."""
    if roster.get(p["id"]) in GONE:
        return True
    rt = ROSTER_TEAM.get(p["id"])
    return bool(rt) and rt != p["team"] and roster.get(p["id"]) == "ACT"


def load_roster_status():
    try:
        path = N.fetch(f"{N.REL}/rosters/roster_{N.season_year()}.csv", f"roster_{N.season_year()}.csv")
        rows = [r for r in N.read_csv(path) if r["gsis_id"]]
        ROSTER_TEAM.clear()
        ROSTER_TEAM.update({r["gsis_id"]: r["team"] for r in rows})
        return {r["gsis_id"]: r["status"] for r in rows}
    except Exception as exc:
        print(f"warning: roster file unavailable ({exc})", file=sys.stderr)
        return {}


def status_of(p, inj, roster):
    rep, prac, injury = inj.get(p["id"], ("", "", ""))
    e = ESPN_INJ.get(norm_name(p["name"]))
    if e:                                   # ESPN is fresher than the weekly file
        rep, injury = e[0], (e[1] or injury)
        if rep == "IR":
            return "IR", injury
    if rep in ("Out", "Doubtful"):
        return ("OUT" if rep == "Out" else "DOUBT"), injury
    if roster.get(p["id"]) == "RES":
        return "IR", injury
    if rep == "Questionable":
        return "Q", injury
    if prac.startswith("Did Not"):
        return "DNP", injury
    return "", injury


def game_rows(p, team, pairs, results=None):
    """One row per (week, opponent) pair; DNP rows for games the player missed."""
    rows = []
    for wk, opp in pairs:
        e = p["log"].get(wk)
        extra = {"r": results.get((wk, team), "")} if results is not None else {}
        if not e or e["team"] != team or (e["att"] + e["car"] + e["tgt"]) == 0:
            rows.append(dict({"w": wk, "o": opp, "x": 1}, **extra))
            continue
        if p["pos"] == "QB":
            s = [e["att"], e["pyds"], e["ptd"], e["ryds"], e["rtd"]]
        elif p["pos"] == "RB":
            s = [e["car"], e["ryds"], e["rec"], e["recy"], e["rtd"] + e["rectd"]]
        else:
            s = [e["tgt"], e["rec"], e["recy"], e["rectd"]]
        rows.append(dict({"w": wk, "o": opp, "s": [int(v) for v in s],
                          "f": 1 if e["gid"] in p.get("ftd_g", ()) else 0}, **extra))
    return rows


def last5(p, team, team_games):
    """Team's last five games; DNP rows for games the player missed."""
    return game_rows(p, team, team_games[team][-5:])


L5_IDX = {"QB": {"att": 0, "yds": 1, "rush": 3}, "RB": {"car": 0, "rush": 1, "rec": 2, "recy": 3},
          "WR": {"tgt": 0, "rec": 1, "recy": 2}, "TE": {"tgt": 0, "rec": 1, "recy": 2}}


def l5_avgs(p, rows):
    """Per-game averages over the games he played in the team's last 5 (same units as the season cells)."""
    played = [r for r in rows if not r.get("x")]
    if not played:
        return None
    return {k: r1(sum(r["s"][i] for r in played) / len(played)) for k, i in L5_IDX.get(p["pos"], {}).items()}


def player_blob(p, team_rz, team_last, team_games, st, injury, opp=None, results=None):
    rz = team_rz.get(p["team"], {"pass": 0, "rush": 0})
    rz_total = max(rz["pass"] + rz["rush"], 1)
    g = p["g"]
    b = {
        "id": p["id"], "n": p["name"], "pos": p["pos"], "g": g,
        "lw": p["last_wk"], "back": st == "" and p["last_wk"] < team_last,
        "st": st, "inj": injury,
        "att": per_game(p["att"], g), "yds": per_game(p["pyds"], g), "ptd": int(p["ptd"]),
        "rush": per_game(p["ryds"], g), "rtd": int(p["rtd"]), "deep": int(p["deep"]),
        "rzp": round(100 * rz["pass"] / rz_total),
        "car": per_game(p["car"], g), "rzc": int(p["rz_car"]), "glc": int(p["gl_car"]),
        "tgt": per_game(p["tgt"], g), "rec": per_game(p["rec"], g),
        "recy": per_game(p["recy"], g), "rztgt": int(p["rz_tgt"]),
        "ypr": r1(p["recy"] / p["rec"]) if p["rec"] else 0.0,
        "td": int(p["rtd"] + p["rectd"]), "ftd": int(p["first_td"]),
        "rzs": round(100 * (p["rz_car"] + p["rz_tgt"]) / rz_total),
        "l5r": last5(p, p["team"], team_games),
        "l5a": None,
        "mtd": sum(1 for e in p["log"].values() if e["rtd"] + e["rectd"] >= 2),
        "vs": game_rows(p, p["team"], [(w, o) for w, o in team_games[p["team"]] if o == opp], results) if opp else [],
    }
    b["l5a"] = l5_avgs(p, b["l5r"])
    return b


def nfl_blob(force_week=None):
    season = N.season_year()
    games, spw, pbp = N.load_all(season)
    players, team_weeks = N.build_players(spw)
    team_rz = N.add_pbp(players, pbp)
    ranks, _pg, order = N.defense_ranks(spw, team_weeks)
    N.write_csvs(players, ranks, _pg)

    unplayed = [int(g["week"]) for g in games if g["result"] == ""]
    week = force_week or (min(unplayed) if unplayed else None)
    if week is None:
        return None
    slate = [g for g in games if int(g["week"]) == week and g["result"] == ""]
    slate.sort(key=lambda g: (g["gameday"], g["gametime"]))

    team_games = {}
    for r in spw:
        team_games.setdefault(r["team"], {})[int(r["week"])] = r["opponent_team"]
    team_games = {t: sorted(d.items()) for t, d in team_games.items()}

    inj = load_injuries(week)
    load_espn_injuries()
    roster = load_roster_status()
    results = {}                                    # (week, team) -> "W 27-20"
    for g in games:
        if g["result"] == "":
            continue
        hs, as_ = int(float(g["home_score"])), int(float(g["away_score"]))
        results[(int(g["week"]), g["home_team"])] = f"{'W' if hs > as_ else 'L' if hs < as_ else 'T'} {hs}-{as_}"
        results[(int(g["week"]), g["away_team"])] = f"{'W' if as_ > hs else 'L' if as_ < hs else 'T'} {as_}-{hs}"
    opp_of = {}
    for g in slate:
        opp_of[g["home_team"]], opp_of[g["away_team"]] = g["away_team"], g["home_team"]

    teams = sorted({t for g in slate for t in (g["home_team"], g["away_team"])})
    out_ranks = {t: {pos: {m: ranks[(t, pos, m)] for m in ms} for pos, ms in order.items()} for t in teams}
    out_players, out_outs, bad_teams = {}, {}, []
    for t in teams:
        last = max(team_weeks[t]) if team_weeks.get(t) else 0
        if not last:
            bad_teams.append(t)
        roster_t = [p for p in players.values() if p["team"] == t and p["g"] >= 3 and not gone(p, roster)]
        # per-game usage rank within position decides who counts as "major"
        major = set()
        for pos, k in MAJOR.items():
            grp = sorted([p for p in roster_t if p["pos"] == pos],
                         key=lambda p: USAGE[pos](p) / p["g"], reverse=True)[:k]
            major.update(p["id"] for p in grp)
        status = {p["id"]: status_of(p, inj, roster) for p in roster_t}
        outs = [p for p in roster_t if p["id"] in major and status[p["id"]][0] in ("OUT", "DOUBT", "IR")]
        out_ids = {p["id"] for p in outs}
        pool = [p for p in players.values() if p["team"] == t and p["g"] > 0
                and p["last_wk"] >= last - 3 and p["id"] not in out_ids and not gone(p, roster)]

        def top(pos, k):
            return sorted([p for p in pool if p["pos"] == pos], key=USAGE[pos], reverse=True)[:k]

        shown = top("QB", 1) + top("RB", 3) + top("WR", 4) + top("TE", 2)
        out_players[t] = [player_blob(p, team_rz, last, team_games, *status.get(p["id"], status_of(p, inj, roster)),
                                      opp=opp_of.get(t), results=results) for p in shown]
        out_outs[t] = [player_blob(p, team_rz, last, team_games, *status[p["id"]]) for p in outs]
        for b, p in zip(out_outs[t], outs):
            b.pop("l5r", None)
            b["missed"] = sum(1 for w in team_weeks[t] if w > p["last_wk"])     # team games since he last played

    def implied(g):
        try:
            tot, spr = float(g["total_line"]), float(g["spread_line"])   # spread_line > 0: home favored
            return round((tot - spr) / 2, 1), round((tot + spr) / 2, 1)
        except (ValueError, TypeError):
            return None, None

    out_games = []
    for g in slate:
        prior = N.prior_meetings(g, games)
        aimp, himp = implied(g)
        out_games.append({
            "id": g["game_id"], "day": g["gameday"], "time": g["gametime"],
            "away": g["away_team"], "home": g["home_team"],
            "arec": N.record(g["away_team"], games), "hrec": N.record(g["home_team"], games),
            "total": g["total_line"], "aml": g["away_moneyline"], "hml": g["home_moneyline"],
            "div": g["div_game"] == "1", "prior": prior, "aimp": aimp, "himp": himp,
        })
    try:
        import weather
        weather.add(slate, out_games)
    except Exception as exc:
        print(f"weather skipped: {exc}", file=sys.stderr)
    if bad_teams:
        print(f"warning: no stats for {bad_teams}", file=sys.stderr)
    return {
        "season": season, "week": week,
        "through": max(int(r["week"]) for r in spw),
        "injuries": bool(inj),
        "games": out_games, "ranks": out_ranks, "players": out_players, "outs": out_outs,
        "order": order,
    }


def emit(name, blob):
    return f"const {name}_DATA = {json.dumps(blob, separators=(',', ':'))};"


def safe(label, fn):
    try:
        return fn()
    except Exception:
        print(f"{label} build failed; page will show 'no data loaded':", file=sys.stderr)
        traceback.print_exc()
        return None


def write_page(blobs):
    tpl = open(os.path.join(HERE, "template.html"), encoding="utf-8").read()
    for name, blob in blobs.items():
        marker = f"// {{{{{name}_DATA}}}}"
        if marker not in tpl:
            sys.exit(f"template is missing {marker}")
        tpl = tpl.replace(marker, emit(name, blob))
    tpl = tpl.replace("{{BUILT_AT}}", C.now_et_iso())
    out = os.path.join(HERE, "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(tpl)
    return out


HIST_CSS = ("body{background:#09090b;color:#fff;font-family:-apple-system,system-ui,sans-serif;max-width:480px;margin:0 auto;padding:16px}"
            "h1{font:700 17px ui-monospace,Menlo,monospace;letter-spacing:.08em;color:#22d3a0}"
            "a{display:flex;justify-content:space-between;padding:12px 10px;margin-top:6px;background:#18181b;border:1px solid #2e2e33;"
            "border-radius:8px;color:#fff;text-decoration:none;font:14px ui-monospace,Menlo,monospace}"
            "a span{color:#a1a1aa}p{color:#a1a1aa;font-size:12px}")


def publish_site(out_dir):
    """Assemble the deployable site: index.html, history/<date>.html for every saved day, and a list page."""
    hist = os.path.join(out_dir, "history")
    os.makedirs(hist, exist_ok=True)
    saved = os.path.join(HERE, "history")
    if os.path.isdir(saved):
        for f in glob.glob(os.path.join(saved, "*.html")):
            if os.path.basename(f) != "index.html":
                shutil.copy(f, hist)
    page = os.path.join(HERE, "index.html")
    shutil.copy(page, os.path.join(out_dir, "index.html"))
    day = str(C.today_et())
    shutil.copy(page, os.path.join(hist, day + ".html"))
    days = sorted((os.path.basename(f)[:-5] for f in glob.glob(os.path.join(hist, "*.html"))
                   if os.path.basename(f) != "index.html"), reverse=True)
    links = "".join(
        f'<a href="{d}.html">{datetime.strptime(d, "%Y-%m-%d").strftime("%a %b %-d, %Y")}<span>{d}</span></a>' for d in days)
    with open(os.path.join(hist, "index.html"), "w", encoding="utf-8") as f:
        f.write('<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                f'<title>BETTORMAN history</title><style>{HIST_CSS}</style></head><body>'
                '<h1>BETTORMAN.SYS · HISTORY</h1><p>Each page is the last build of that day. <a href="../" style="display:inline;background:none;border:none;padding:0;color:#00e5ff">back to today</a></p>'
                f'{links}</body></html>')
    return day, len(days)


def main():
    force = None
    if "--week" in sys.argv:
        force = int(sys.argv[sys.argv.index("--week") + 1])
    only = [a for a in sys.argv[1:] if a.upper() in ("NFL", "NBA", "NHL")]
    want = lambda s: not only or s in [a.upper() for a in only]
    blobs = {
        "NFL": safe("NFL", lambda: nfl_blob(force)) if want("NFL") else None,
        "NBA": safe("NBA", nba_data.build) if want("NBA") else None,
        "NHL": safe("NHL", nhl_data.build) if want("NHL") else None,
    }
    for name, blob in blobs.items():
        if blob:
            blob["looks"] = safe(name + " looks", lambda: looks.make(name, blob)) or []
    out = write_page(blobs)
    if "--site" in sys.argv:
        day, n = publish_site(sys.argv[sys.argv.index("--site") + 1])
        print(f"site assembled: {day} (+{n} days in history)")
    if "--strict" in sys.argv and not any(blobs.values()):
        sys.exit("no sport produced data; refusing to publish an empty page")
    parts = []
    for name, blob in blobs.items():
        parts.append(f"{name}: " + (f"{len(blob['games'])} games" if blob else "no data"))
    print(f"wrote {out} ({os.path.getsize(out) // 1024} KB)  " + " | ".join(parts))


if __name__ == "__main__":
    main()
