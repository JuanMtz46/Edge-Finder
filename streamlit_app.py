"""
Football edge finder: a small web page for NFL and college moneylines.

For each game it strips out the book's cut (the "vig") to get each team's
fair win chance, then flags any price that pays more than it should.

The API key does NOT go in this file. It goes in the Streamlit app's
Secrets box, on one line:  ODDS_API_KEY = "your key"
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

SPORTS = {"NFL": "americanfootball_nfl", "College": "americanfootball_ncaaf"}
MIN_EDGE = 0.02        # flag a price when it beats fair value by 2% or more
MIN_OTHER_BOOKS = 3    # need at least this many other books to trust "fair"
MY_TIME = ZoneInfo("America/Chicago")


# ---------- the math ----------

def decimal_odds(american):
    """Total paid back per $1 bet: +130 -> 2.30, -150 -> 1.67."""
    return 1 + (american / 100 if american > 0 else 100 / -american)


def fair_chance(price, other_price):
    """One team's win chance at one book, with the book's cut removed."""
    raw, other_raw = 1 / decimal_odds(price), 1 / decimal_odds(other_price)
    return raw / (raw + other_raw)


def read_books(game):
    """List of (book, away price, home price) for one game."""
    home, away = game["home_team"], game["away_team"]
    rows = []
    for book in game.get("bookmakers", []):
        for market in book["markets"]:
            if market["key"] != "h2h":
                continue
            prices = {o["name"]: o["price"] for o in market["outcomes"]}
            if set(prices) == {home, away}:
                rows.append((book["title"], prices[away], prices[home]))
    return rows


def rate_teams(game):
    """Best price, fair chance and edge for each team, away team first.

    Each price is judged against the OTHER books, so a book that is out of
    line can't drag the fair number toward itself.
    """
    rows = read_books(game)
    teams = []
    for side, name in ((1, game["away_team"]), (2, game["home_team"])):
        if not rows:
            break
        best = max(rows, key=lambda r: r[side])
        others = [r for r in rows if r is not best]
        fair = edge = None
        if len(others) >= MIN_OTHER_BOOKS:
            fair = sum(fair_chance(r[side], r[3 - side]) for r in others) / len(others)
            edge = fair * decimal_odds(best[side]) - 1
        teams.append({"team": name, "price": best[side], "book": best[0],
                      "fair": fair, "edge": edge})
    return teams


# ---------- getting the odds ----------

@st.cache_data(ttl=3600, show_spinner="Getting odds...")
def get_games(sport_key, _api_key):
    """Upcoming games, requests left, and the time fetched. Kept for an hour."""
    settings = urllib.parse.urlencode({
        "apiKey": _api_key, "regions": "us",
        "markets": "h2h", "oddsFormat": "american",
    })
    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/?{settings}"
    with urllib.request.urlopen(url, timeout=20) as response:
        left = response.headers.get("x-requests-remaining")
        return json.load(response), left, datetime.now(timezone.utc)


def start_time(game):
    return datetime.fromisoformat(game["commence_time"].replace("Z", "+00:00"))


# ---------- the page ----------

def show_game(game, teams):
    with st.container(border=True):
        st.markdown(f"**{game['away_team']} at {game['home_team']}**")
        st.caption(f"{start_time(game).astimezone(MY_TIME):%a %b %d, %I:%M %p} Central")
        if not teams:
            st.write("No odds posted yet.")
        for t in teams:
            line = f"{t['team']}: **{t['price']:+}** at {t['book']}"
            if t["fair"] is None:
                line += ", not enough books for a fair number"
            else:
                line += f", fair chance {t['fair']:.0%}"
            if t["edge"] is not None and t["edge"] >= MIN_EDGE:
                st.success(f"{line}, edge {t['edge']:+.1%}")
            else:
                st.markdown(line)


def main():
    st.set_page_config(page_title="Football edge finder", page_icon="🏈")
    st.title("Football edge finder")

    try:
        api_key = str(st.secrets["ODDS_API_KEY"]).strip()
    except (KeyError, FileNotFoundError):
        st.error("No API key yet. Add ODDS_API_KEY in this app's Secrets.")
        return

    sport = st.radio("League", list(SPORTS), horizontal=True)
    only_edges = st.toggle("Only show flagged games")

    try:
        games, left, fetched = get_games(SPORTS[sport], api_key)
    except urllib.error.HTTPError as error:
        if error.code == 401:
            st.error("Key refused. Check it's right and has requests left.")
        else:
            st.error(f"The odds service returned error {error.code}. Try again later.")
        return
    except OSError:
        st.error("Couldn't reach the odds service. Try again in a minute.")
        return

    now = datetime.now(timezone.utc)
    upcoming = sorted((g for g in games if start_time(g) > now), key=start_time)
    shown = 0
    for game in upcoming:
        teams = rate_teams(game)
        flagged = any(t["edge"] is not None and t["edge"] >= MIN_EDGE for t in teams)
        if only_edges and not flagged:
            continue
        show_game(game, teams)
        shown += 1
    if not shown:
        st.info("Nothing flagged right now. Passing is fine." if only_edges and upcoming
                else "No upcoming games with odds right now.")

    st.caption(
        f"Odds from {fetched.astimezone(MY_TIME):%I:%M %p} Central, refreshed at most hourly. "
        f"API requests left: {left or 'unknown'}. "
        "Green means the price beats the other books' average, not that the team will win. "
        "Check the price and the injury news before betting."
    )


main()
