import os
import json
import math
from datetime import datetime
from zoneinfo import ZoneInfo
import requests

API_KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()
BASE_URL = "https://v3.football.api-sports.io"
HEADERS = {"x-apisports-key": API_KEY}

TARGET_LEAGUES = {
    39: "England - Premier League",
    40: "England - Championship",
    48: "England - EFL Cup",
    140: "Spain - La Liga",
    141: "Spain - Segunda División",
    143: "Spain - Copa del Rey",
    135: "Italy - Serie A",
    137: "Italy - Coppa Italia",
    78: "Germany - Bundesliga",
    61: "France - Ligue 1",
    203: "Turkey - Süper Lig",
    88: "Netherlands - Eredivisie",
    94: "Portugal - Primeira Liga",
}

MAX_DETAILED_MATCHES = 25


def api_get(endpoint: str, params: dict) -> list:
    res = requests.get(f"{BASE_URL}/{endpoint}", headers=HEADERS, params=params, timeout=20)
    res.raise_for_status()
    payload = res.json()
    if payload.get("errors"):
        print(f"API warning on {endpoint}: {payload['errors']}")
    return payload.get("response", [])


def poisson_prob(lmbda: float, k: int) -> float:
    return (math.exp(-lmbda) * (lmbda ** k)) / math.factorial(k)


def calc_poisson_markets(home_xg: float, away_xg: float) -> dict:
    p_home = p_draw = p_away = p_btts = p_over25 = 0.0
    for h in range(7):
        ph = poisson_prob(home_xg, h)
        for a in range(7):
            pa = poisson_prob(away_xg, a)
            p = ph * pa
            if h > a:
                p_home += p
            elif h == a:
                p_draw += p
            else:
                p_away += p
            if h > 0 and a > 0:
                p_btts += p
            if h + a > 2:
                p_over25 += p
    return {
        "prob_1": round(p_home * 100, 1),
        "prob_x": round(p_draw * 100, 1),
        "prob_2": round(p_away * 100, 1),
        "prob_btts": round(p_btts * 100, 1),
        "prob_over25": round(p_over25 * 100, 1),
    }


def main():
    bkk_tz = ZoneInfo("Asia/Bangkok")
    today_str = datetime.now(bkk_tz).strftime("%Y-%m-%d")

    all_fixtures = api_get("fixtures", {"date": today_str, "timezone": "Asia/Bangkok"})
    filtered = [f for f in all_fixtures if f["league"]["id"] in TARGET_LEAGUES]
    print(f"Found {len(filtered)} fixtures in target leagues for {today_str}.")

    matches_out = []
    for idx, f in enumerate(filtered):
        fx_id = f["fixture"]["id"]
        home = f["teams"]["home"]["name"]
        away = f["teams"]["away"]["name"]
        kickoff_iso = f["fixture"]["date"]
        status_short = f["fixture"]["status"]["short"]

        entry = {
            "id": fx_id,
            "league_id": f["league"]["id"],
            "league": TARGET_LEAGUES.get(f["league"]["id"], f["league"]["name"]),
            "kickoff": kickoff_iso,
            "status": status_short,
            "home": home,
            "away": away,
            "goals_home": f["goals"]["home"],
            "goals_away": f["goals"]["away"],
            "form_home": "",
            "form_away": "",
            "odds": {"1": None, "X": None, "2": None, "O2.5": None, "BTTS": None},
            "probs": {"prob_1": 33.3, "prob_x": 33.3, "prob_2": 33.3, "prob_btts": 50.0, "prob_over25": 50.0},
            "pick": "-",
            "advice": "",
        }

        if idx < MAX_DETAILED_MATCHES and status_short in ("NS", "TBD"):
            preds = api_get("predictions", {"fixture": fx_id})
            if preds:
                p0 = preds[0]
                teams_data = p0.get("teams", {})
                h_stats = teams_data.get("home", {}).get("league", {})
                a_stats = teams_data.get("away", {}).get("league", {})

                entry["form_home"] = (h_stats.get("form") or "")[-5:]
                entry["form_away"] = (a_stats.get("form") or "")[-5:]
                entry["advice"] = p0.get("predictions", {}).get("advice", "")

                h_for = float(h_stats.get("goals", {}).get("for", {}).get("average", {}).get("home") or 1.3)
                a_ag = float(a_stats.get("goals", {}).get("against", {}).get("average", {}).get("away") or 1.3)
                a_for = float(a_stats.get("goals", {}).get("for", {}).get("average", {}).get("away") or 1.1)
                h_ag = float(h_stats.get("goals", {}).get("against", {}).get("average", {}).get("home") or 1.1)

                home_xg = max(0.3, (h_for + a_ag) / 2.0)
                away_xg = max(0.3, (a_for + h_ag) / 2.0)
                entry["home_xg"] = round(home_xg, 2)
                entry["away_xg"] = round(away_xg, 2)
                entry["probs"] = calc_poisson_markets(home_xg, away_xg)

                probs = entry["probs"]
                if probs["prob_1"] >= 55:
                    entry["pick"] = "1"
                elif probs["prob_2"] >= 50:
                    entry["pick"] = "2"
                elif probs["prob_1"] + probs["prob_x"] >= 72:
                    entry["pick"] = "1X"
                elif probs["prob_2"] + probs["prob_x"] >= 70:
                    entry["pick"] = "X2"
                else:
                    entry["pick"] = "X"

            odds_resp = api_get("odds", {"fixture": fx_id})
            if odds_resp and odds_resp[0].get("bookmakers"):
                bets = odds_resp[0]["bookmakers"][0].get("bets", [])
                for bet in bets:
                    if bet["name"] == "Match Winner":
                        for val in bet["values"]:
                            if val["value"] == "Home":
                                entry["odds"]["1"] = float(val["odd"])
                            elif val["value"] == "Draw":
                                entry["odds"]["X"] = float(val["odd"])
                            elif val["value"] == "Away":
                                entry["odds"]["2"] = float(val["odd"])
                    elif bet["name"] == "Goals Over/Under":
                        for val in bet["values"]:
                            if val["value"] == "Over 2.5":
                                entry["odds"]["O2.5"] = float(val["odd"])
                    elif bet["name"] == "Both Teams Score":
                        for val in bet["values"]:
                            if val["value"] == "Yes":
                                entry["odds"]["BTTS"] = float(val["odd"])

        matches_out.append(entry)

    output = {
        "updated_at": datetime.now(bkk_tz).strftime("%Y-%m-%d %H:%M +07"),
        "date": today_str,
        "count": len(matches_out),
        "matches": matches_out,
    }

    with open("matches.json", "w", encoding="utf-8") as fp:
        json.dump(output, fp, indent=2, ensure_ascii=False)
    print(f"Saved {len(matches_out)} matches to matches.json")


if __name__ == "__main__":
    main()
