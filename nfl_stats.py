#!/usr/bin/env python3
"""NFL stats: this week's games with matchup ranks and player usage.

  python3 nfl_stats.py            next unplayed week, all games
  python3 nfl_stats.py KC LA      only games involving those teams
  python3 nfl_stats.py 13         a specific week

Data: nflverse (free GitHub releases), cached in ./data/nfl and refreshed when
older than 4 hours. Standard library only. Also writes players.csv and
defense_ranks.csv into ./data/nfl for the app build later.

Defense ranks are out of 32: 32 = allows the MOST (worst defense, green),
1 = allows the least (best defense, red).
"""
import csv
import gzip
import os
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import date

import common as C

REL = "https://github.com/nflverse/nflverse-data/releases/download"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data", "nfl")
MAX_AGE = 4 * 3600
POS = {"QB": "QB", "RB": "RB", "FB": "RB", "WR": "WR", "TE": "TE"}


def n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def season_year():
    t = C.today_et()
    return t.year if t.month >= 6 else t.year - 1


def fetch(url, name):
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, name)
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < MAX_AGE:
        return path
    print(f"downloading {name} ...", file=sys.stderr)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    tmp = path + ".part"
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
        f.write(r.read())
    os.replace(tmp, path)
    return path


def read_csv(path, gz=False):
    opener = gzip.open if gz else open
    with opener(path, "rt", newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


# ---------- loading ----------

def load_all(season):
    games_p = fetch(f"{REL}/schedules/games.csv", "games.csv")
    spw_p = fetch(f"{REL}/stats_player/stats_player_week_{season}.csv", f"spw_{season}.csv")
    pbp_p = fetch(f"{REL}/pbp/play_by_play_{season}.csv.gz", f"pbp_{season}.csv.gz")
    games = [g for g in read_csv(games_p) if g["season"] == str(season) and g["game_type"] == "REG"]
    spw = [r for r in read_csv(spw_p) if r["season_type"] == "REG"]
    return games, spw, pbp_p


def build_players(spw):
    players = {}
    team_weeks = defaultdict(set)
    for r in spw:
        team_weeks[r["team"]].add(int(r["week"]))
        pos = POS.get(r["position"])
        if not pos:
            continue
        wk = int(r["week"])
        used = n(r["attempts"]) + n(r["carries"]) + n(r["targets"])
        p = players.setdefault(r["player_id"], {
            "id": r["player_id"], "name": r["player_display_name"], "pos": pos,
            "team": r["team"], "last_wk": 0, "team_wk": 0, "g": 0,
            "att": 0, "pyds": 0, "ptd": 0, "car": 0, "ryds": 0, "rtd": 0,
            "tgt": 0, "rec": 0, "recy": 0, "rectd": 0,
            "rz_car": 0, "gl_car": 0, "rz_tgt": 0, "deep": 0, "first_td": 0,
        })
        if wk >= p["team_wk"]:
            p["team_wk"], p["team"] = wk, r["team"]
        if used > 0:
            p["g"] += 1
            p["last_wk"] = max(p["last_wk"], wk)
        p.setdefault("log", {})[wk] = {
            "team": r["team"], "opp": r["opponent_team"], "gid": r["game_id"],
            "att": n(r["attempts"]), "pyds": n(r["passing_yards"]), "ptd": n(r["passing_tds"]),
            "car": n(r["carries"]), "ryds": n(r["rushing_yards"]), "rtd": n(r["rushing_tds"]),
            "tgt": n(r["targets"]), "rec": n(r["receptions"]), "recy": n(r["receiving_yards"]),
            "rectd": n(r["receiving_tds"]),
        }
        p["att"] += n(r["attempts"]); p["pyds"] += n(r["passing_yards"]); p["ptd"] += n(r["passing_tds"])
        p["car"] += n(r["carries"]); p["ryds"] += n(r["rushing_yards"]); p["rtd"] += n(r["rushing_tds"])
        p["tgt"] += n(r["targets"]); p["rec"] += n(r["receptions"])
        p["recy"] += n(r["receiving_yards"]); p["rectd"] += n(r["receiving_tds"])
    return players, team_weeks


def add_pbp(players, pbp_path):
    """Red zone usage, deep passes, first TDs, team red zone pass/rush split."""
    team_rz = defaultdict(lambda: {"pass": 0, "rush": 0})
    by_game = defaultdict(list)
    for r in read_csv(pbp_path, gz=True):
        by_game[r["game_id"]].append(r)
    first_tds = 0
    for gid, plays in by_game.items():
        plays.sort(key=lambda r: n(r["play_id"]))
        for r in plays:
            if r["touchdown"] == "1" and r["td_player_id"] and r["two_point_attempt"] != "1":
                p = players.get(r["td_player_id"])
                if p:
                    p["first_td"] += 1
                    p.setdefault("ftd_g", set()).add(gid)
                first_tds += 1
                break
        for r in plays:
            if r["two_point_attempt"] == "1" or r["qb_kneel"] == "1" or not r["posteam"]:
                continue
            yl = n(r["yardline_100"]) if r["yardline_100"] != "" else 999
            is_pass, is_rush = r["pass_attempt"] == "1", r["rush_attempt"] == "1"
            if is_pass and r["passer_player_id"] and r["air_yards"] != "" and n(r["air_yards"]) >= 20:
                p = players.get(r["passer_player_id"])
                if p:
                    p["deep"] += 1
            if yl <= 20:
                if is_pass:
                    team_rz[r["posteam"]]["pass"] += 1
                    p = players.get(r["receiver_player_id"])
                    if p:
                        p["rz_tgt"] += 1
                elif is_rush:
                    team_rz[r["posteam"]]["rush"] += 1
                    p = players.get(r["rusher_player_id"])
                    if p:
                        p["rz_car"] += 1
                        if yl <= 5:
                            p["gl_car"] += 1
    return team_rz


def defense_ranks(spw, team_weeks):
    """Per defense, per position: allowed per game, ranked 1-32 (32 = worst D)."""
    tot = defaultdict(lambda: defaultdict(float))
    for r in spw:
        pos = POS.get(r["position"])
        if not pos or not r["opponent_team"]:
            continue
        t = tot[(r["opponent_team"], pos)]
        t["pyds"] += n(r["passing_yards"]); t["ptd"] += n(r["passing_tds"])
        t["ryds"] += n(r["rushing_yards"]); t["rtd"] += n(r["rushing_tds"])
        t["recy"] += n(r["receiving_yards"]); t["rec"] += n(r["receptions"])
        t["rectd"] += n(r["receiving_tds"])
    metrics = {
        "QB": {"pass": lambda t: t["pyds"], "pTD": lambda t: t["ptd"], "rush": lambda t: t["ryds"]},
        "RB": {"rush": lambda t: t["ryds"], "rec": lambda t: t["recy"], "TD": lambda t: t["rtd"] + t["rectd"]},
        "WR": {"yds": lambda t: t["recy"], "rec": lambda t: t["rec"], "TD": lambda t: t["rectd"]},
        "TE": {"yds": lambda t: t["recy"], "rec": lambda t: t["rec"], "TD": lambda t: t["rectd"]},
    }
    teams = sorted(team_weeks)
    ranks, per_game = {}, {}
    for pos, ms in metrics.items():
        for m, fn in ms.items():
            vals = {tm: fn(tot[(tm, pos)]) / max(len(team_weeks[tm]), 1) for tm in teams}
            for rank, tm in enumerate(sorted(teams, key=lambda x: vals[x]), start=1):
                ranks[(tm, pos, m)] = rank
                per_game[(tm, pos, m)] = vals[tm]
    return ranks, per_game, {pos: list(ms) for pos, ms in metrics.items()}


# ---------- display ----------

COLORS = [(5, 196), (11, 208), (16, 226), (21, 255), (27, 51), (32, 46)]


def color_rank(r):
    s = f"{r:>2}"
    if not sys.stdout.isatty():
        return s
    for cutoff, code in COLORS:
        if r <= cutoff:
            return f"\033[1;38;5;{code}m{s}\033[0m"
    return s


def pg(total, g):
    return total / g if g else 0.0


def player_line(p, team_rz, ranks, team_last):
    g, nm = p["g"], p["name"][:17].ljust(17)
    warn = ""
    if p["last_wk"] < team_last:
        warn = f"  !! last played wk {p['last_wk']}"
    rz = team_rz.get(p["team"], {"pass": 0, "rush": 0})
    rz_total = max(rz["pass"] + rz["rush"], 1)
    if p["pos"] == "QB":
        pass_pct = 100 * rz["pass"] / rz_total
        return (f"  QB {nm} att {pg(p['att'], g):4.1f}/g  yds {pg(p['pyds'], g):5.1f}/g  pTD {p['ptd']:.0f}"
                f"  rush {pg(p['ryds'], g):4.1f}/g  rTD {p['rtd']:.0f}  deep {p['deep']}"
                f"  | team RZ pass {pass_pct:.0f}% / rush {100 - pass_pct:.0f}%{warn}")
    share = 100 * (p["rz_car"] + p["rz_tgt"]) / rz_total
    td = p["rtd"] + p["rectd"]
    if p["pos"] == "RB":
        return (f"  RB {nm} car {pg(p['car'], g):4.1f}/g  rush {pg(p['ryds'], g):5.1f}/g  RZcar {p['rz_car']}"
                f"  GLcar {p['gl_car']}  | rec {pg(p['rec'], g):3.1f}/g  recY {pg(p['recy'], g):4.1f}/g"
                f"  | TD {td:.0f}  1stTD {p['first_td']}  RZ% {share:.0f}{warn}")
    return (f"  {p['pos']} {nm} tgt {pg(p['tgt'], g):4.1f}/g  rec {pg(p['rec'], g):3.1f}/g  recY {pg(p['recy'], g):5.1f}/g"
            f"  RZtgt {p['rz_tgt']}  | TD {td:.0f}  1stTD {p['first_td']}  RZ% {share:.0f}{warn}")


def pick_players(players, team, team_last_wk):
    pool = [p for p in players.values() if p["team"] == team and p["g"] > 0
            and p["last_wk"] >= team_last_wk - 3]
    def top(pos, key, k):
        return sorted([p for p in pool if p["pos"] == pos], key=key, reverse=True)[:k]
    return (top("QB", lambda p: p["att"], 1) + top("RB", lambda p: p["car"] + p["tgt"], 2)
            + top("WR", lambda p: p["tgt"], 3) + top("TE", lambda p: p["tgt"], 1))


def matchup_ranks(off, dfn, ranks, order):
    parts = []
    for pos, ms in order.items():
        parts.append(pos + " " + " ".join(f"{m}:{color_rank(ranks[(dfn, pos, m)])}" for m in ms))
    return "   ".join(parts)


def record(team, games):
    w = l = t = 0
    for g in games:
        if g["result"] == "":
            continue
        res = n(g["result"])
        if team == g["home_team"]:
            diff = res
        elif team == g["away_team"]:
            diff = -res
        else:
            continue
        w, l, t = (w + 1, l, t) if diff > 0 else (w, l + 1, t) if diff < 0 else (w, l, t + 1)
    return f"{w}-{l}" + (f"-{t}" if t else "")


def prior_meetings(g, games):
    out = []
    for o in games:
        if o["game_id"] != g["game_id"] and o["result"] != "" and {o["home_team"], o["away_team"]} == {g["home_team"], g["away_team"]}:
            hs, as_ = int(n(o["home_score"])), int(n(o["away_score"]))
            out.append(f"wk{o['week']}: {o['home_team']} {hs}-{as_} {o['away_team']}")
    return out


def fmt_ml(x):
    return "n/a" if x == "" else f"{int(n(x)):+d}"


def write_csvs(players, ranks, per_game):
    os.makedirs(DATA, exist_ok=True)
    cols = ["id", "name", "pos", "team", "g", "last_wk", "att", "pyds", "ptd", "car", "ryds", "rtd",
            "tgt", "rec", "recy", "rectd", "rz_car", "gl_car", "rz_tgt", "deep", "first_td"]
    with open(os.path.join(DATA, "players.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for p in players.values():
            w.writerow([p[c] for c in cols])
    with open(os.path.join(DATA, "defense_ranks.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["team", "pos", "metric", "allowed_per_game", "rank_32_is_worst_defense"])
        for (tm, pos, m), r in sorted(ranks.items()):
            w.writerow([tm, pos, m, round(per_game[(tm, pos, m)], 2), r])


def main():
    args = sys.argv[1:]
    week = next((int(a) for a in args if a.isdigit()), None)
    teams = {a.upper() for a in args if not a.isdigit()}
    season = season_year()
    games, spw, pbp_path = load_all(season)
    players, team_weeks = build_players(spw)
    team_rz = add_pbp(players, pbp_path)
    ranks, per_game, order = defense_ranks(spw, team_weeks)
    write_csvs(players, ranks, per_game)

    missing = {t for g in games for t in (g["home_team"], g["away_team"])} - set(team_weeks)
    if missing and team_weeks:
        print(f"warning: teams in schedule but not in stats: {sorted(missing)}", file=sys.stderr)
    if week is None:
        unplayed = [int(g["week"]) for g in games if g["result"] == ""]
        if not unplayed:
            print("No unplayed games left this season.")
            return
        week = min(unplayed)
    slate = [g for g in games if int(g["week"]) == week and g["result"] == ""]
    if teams:
        slate = [g for g in slate if g["home_team"] in teams or g["away_team"] in teams]
    slate.sort(key=lambda g: (g["gameday"], g["gametime"]))
    last_updated = max((int(r["week"]) for r in spw), default=0)
    print(f"NFL {season} week {week}  (stats through week {last_updated})")
    print("Defense ranks /32: 32 = allows the most (worst D, green), 1 = allows the least (red)")
    for g in slate:
        a, h = g["away_team"], g["home_team"]
        div = "  DIVISION" if g["div_game"] == "1" else ""
        prior = prior_meetings(g, [x for x in read_csv(os.path.join(DATA, "games.csv")) if x["season"] == str(season)])
        prior_txt = "played " + "; ".join(prior) if prior else "first meeting"
        print("\n" + "=" * 100)
        print(f"{a} ({record(a, games)}) @ {h} ({record(h, games)})  {g['gameday']} {g['gametime']} ET"
              f" | total {g['total_line']} | ML {fmt_ml(g['away_moneyline'])}/{fmt_ml(g['home_moneyline'])}"
              f" | {prior_txt}{div}")
        for off, dfn in ((a, h), (h, a)):
            print(f"\n {off} offense vs {dfn} defense   {matchup_ranks(off, dfn, ranks, order)}")
            last_wk = max(team_weeks[off]) if team_weeks[off] else 0
            for p in pick_players(players, off, last_wk):
                print(player_line(p, team_rz, ranks, last_wk))
    print("\nSaved data/nfl/players.csv and data/nfl/defense_ranks.csv")


if __name__ == "__main__":
    main()
