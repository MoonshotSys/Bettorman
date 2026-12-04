"""Kickoff weather per NFL game (Open-Meteo forecast, no key). Never fails the build."""
from datetime import datetime, timedelta
import common as C

# home team -> (lat, lon, roof) ; roof: D fixed dome, R retractable, O open air
ST = {
 "ARI": (33.5276, -112.2626, "R"), "ATL": (33.7554, -84.4009, "R"), "BAL": (39.2780, -76.6227, "O"),
 "BUF": (42.7738, -78.7870, "O"), "CAR": (35.2258, -80.8528, "O"), "CHI": (41.8623, -87.6167, "O"),
 "CIN": (39.0955, -84.5161, "O"), "CLE": (41.5061, -81.6995, "O"), "DAL": (32.7473, -97.0945, "R"),
 "DEN": (39.7439, -105.0201, "O"), "DET": (42.3400, -83.0456, "D"), "GB": (44.5013, -88.0622, "O"),
 "HOU": (29.6847, -95.4107, "R"), "IND": (39.7601, -86.1639, "R"), "JAX": (30.3239, -81.6373, "O"),
 "KC": (39.0489, -94.4839, "O"), "LV": (36.0909, -115.1833, "D"), "LAC": (33.9535, -118.3392, "D"),
 "LA": (33.9535, -118.3392, "D"), "MIA": (25.9580, -80.2389, "O"), "MIN": (44.9738, -93.2577, "D"),
 "NE": (42.0909, -71.2643, "O"), "NO": (29.9511, -90.0812, "D"), "NYG": (40.8135, -74.0745, "O"),
 "NYJ": (40.8135, -74.0745, "O"), "PHI": (39.9008, -75.1675, "O"), "PIT": (40.4468, -80.0158, "O"),
 "SEA": (47.5952, -122.3316, "O"), "SF": (37.4030, -121.9700, "O"), "TB": (27.9759, -82.5033, "O"),
 "TEN": (36.1665, -86.7713, "O"), "WAS": (38.9076, -76.8645, "O"),
}
CODES = [(0, "Clear"), (3, "Cloudy"), (48, "Fog"), (57, "Drizzle"), (67, "Rain"), (77, "Snow"),
         (82, "Rain"), (86, "Snow"), (99, "Storms")]


def sky(code):
    for hi, name in CODES:
        if code <= hi:
            return name
    return ""


def kick_utc(g):
    h, m = [int(x) for x in g["gametime"].split(":")[:2]]
    d = datetime.fromisoformat(g["gameday"]) + timedelta(hours=h, minutes=m)
    guess = d + timedelta(hours=5)
    return d - timedelta(hours=C.et_offset_hours(guess))


def one(g):
    """-> {"roof": "D|R|O", "t","w","pop","sky"} or {"roof":...} when no forecast."""
    home = g["home_team"]
    lat, lon, roof = ST.get(home, (None, None, "O"))
    out = {"roof": roof}
    rf = (g.get("roof") or "").lower()
    if rf == "dome":
        out["roof"] = "D"
    elif roof == "R" and rf in ("closed", "open"):
        out["cf"] = rf          # confirmed by the schedule feed
    if out["roof"] == "D" or lat is None:
        return out
    try:
        ku = kick_utc(g)
        day = ku.date().isoformat()
        j = C.get_json(f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
                       "&hourly=temperature_2m,wind_speed_10m,precipitation_probability,weather_code"
                       f"&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=UTC&start_date={day}&end_date={day}",
                       retries=2, timeout=20)
        hr = j["hourly"]
        i = min(ku.hour + (1 if ku.minute >= 30 else 0), 23)
        out.update(t=round(hr["temperature_2m"][i]), w=round(hr["wind_speed_10m"][i]),
                   pop=hr["precipitation_probability"][i], sky=sky(hr["weather_code"][i] or 0))
    except Exception as exc:
        print(f"weather: {home} failed: {exc}")
    if out["roof"] == "R" and out.get("t") is not None and "cf" not in out:
        bad = out["t"] <= 50 or out["t"] >= 92 or out["pop"] >= 40 or out["w"] >= 20
        out["cf"] = "likely closed" if bad else "likely open"
    return out


def add(games_raw, out_games):
    by = {g["game_id"]: g for g in games_raw}
    for og in out_games:
        try:
            og["wx"] = one(by[og["id"]])
        except Exception as exc:
            print(f"weather: skip {og['id']}: {exc}")
