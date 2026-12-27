"""
Football edge finder: a small web page for NFL and college odds.

Covers moneylines, spreads and totals. For each bet it strips out the book's
cut (the "vig") to get the fair chance, then flags any price that pays more
than it should. Spreads and totals are only compared at the same number.

The API key does NOT go in this file. It goes in the Streamlit app's
Secrets box, on one line:  ODDS_API_KEY = "your key"
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

SPORTS = {"NFL": "americanfootball_nfl", "College": "americanfootball_ncaaf"}
BETS = {"Moneyline": "h2h", "Spread": "spreads", "Total": "totals"}
MIN_EDGE = 0.02        # flag a price when it beats fair value by 2% or more
MIN_OTHER_BOOKS = 3    # need at least this many other books to trust "fair"
MY_TIME = ZoneInfo("America/Chicago")


# ---------- the math ----------

def decimal_odds(american):
    """Total paid back per $1 bet: +130 -> 2.30, -150 -> 1.67."""
    return 1 + (american / 100 if american > 0 else 100 / -american)


def fair_chance(price, other_price):
    """One side's chance at one book, with the book's cut removed."""
    raw, other_raw = 1 / decimal_odds(price), 1 / decimal_odds(other_price)
    return raw / (raw + other_raw)


def read_side(game, market_key, side):
    """Every book's offer on one side: book, point, price, other side's price."""
    offers = []
    for book in game.get("bookmakers", []):
        for market in book["markets"]:
            if market["key"] != market_key or len(market["outcomes"]) != 2:
                continue
            mine = [o for o in market["outcomes"] if o["name"] == side]
            other = [o for o in market["outcomes"] if o["name"] != side]
            if len(mine) == 1:
                offers.append({"book": book["title"], "point": mine[0].get("point"),
                               "price": mine[0]["price"], "other": other[0]["price"]})
    return offers


def rate_line(offers):
    """Best price at one number, judged against the OTHER books at that number.

    Leaving the best book out means a book that is out of line can't drag
    the fair number toward itself.
    """
    best = max(offers, key=lambda o: o["price"])
    others = [o for o in offers if o is not best]
    fair = edge = None
    if len(others) >= MIN_OTHER_BOOKS:
        fair = sum(fair_chance(o["price"], o["other"]) for o in others) / len(others)
        edge = fair * decimal_odds(best["price"]) - 1
    return {**best, "fair": fair, "edge": edge}


def is_flagged(bet):
    return bet["edge"] is not None and bet["edge"] >= MIN_EDGE


def rate_game(game, market_key):
    """One rated bet for each side of the game."""
    if market_key == "totals":
        sides = ["Over", "Under"]
    else:
        sides = [game["away_team"], game["home_team"]]
    bets = []
    for side in sides:
        offers = read_side(game, market_key, side)
        if not offers:
            continue
        lines = {}
        for offer in offers:
            lines.setdefault(offer["point"], []).append(offer)
        # Show the number most books have, unless another number has a flagged edge.
        usual = Counter(o["point"] for o in offers).most_common(1)[0][0]
        bet = rate_line(lines[usual])
        flagged = [b for b in map(rate_line, lines.values()) if is_flagged(b)]
        if flagged:
            bet = max(flagged, key=lambda b: b["edge"])
        # A friendlier number somewhere else is worth seeing, but can't be rated.
        bet["better"] = None
        if bet["point"] is not None:
            good = -1 if side == "Over" else 1  # Over wants low, the rest want high
            top = max(offers, key=lambda o: (good * o["point"], o["price"]))
            if good * top["point"] > good * bet["point"]:
                bet["better"] = top
        bets.append({"side": side, **bet})
    return bets


# ---------- getting the odds ----------

@st.cache_data(ttl=3600, show_spinner="Getting odds...")
def get_games(sport_key, market_key, _api_key):
    """Upcoming games, requests left, and the time fetched. Kept for an hour."""
    settings = urllib.parse.urlencode({
        "apiKey": _api_key, "regions": "us",
        "markets": market_key, "oddsFormat": "american",
    })
    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/?{settings}"
    with urllib.request.urlopen(url, timeout=20) as response:
        left = response.headers.get("x-requests-remaining")
        return json.load(response), left, datetime.now(timezone.utc)


def start_time(game):
    return datetime.fromisoformat(game["commence_time"].replace("Z", "+00:00"))


# ---------- the page ----------

def show_point(point, market_key):
    if point is None:
        return ""
    return f" {point:g}" if market_key == "totals" else f" {point:+g}"


def show_game(game, bets, market_key):
    with st.container(border=True):
        st.markdown(f"**{game['away_team']} at {game['home_team']}**")
        st.caption(f"{start_time(game).astimezone(MY_TIME):%a %b %d, %I:%M %p} Central")
        if not bets:
            st.write("No odds posted yet.")
        for bet in bets:
            line = (f"{bet['side']}{show_point(bet['point'], market_key)}: "
                    f"**{bet['price']:+}** at {bet['book']}")
            if bet["fair"] is None:
                line += ", not enough books for a fair number"
            else:
                line += f", fair chance {bet['fair']:.0%}"
            if is_flagged(bet):
                st.success(f"{line}, edge {bet['edge']:+.1%}")
            else:
                st.markdown(line)
            if bet["better"]:
                top = bet["better"]
                st.caption(f"Better number, not rated:{show_point(top['point'], market_key)} "
                           f"({top['price']:+}) at {top['book']}")


def main():
    st.set_page_config(page_title="Football edge finder", page_icon="🏈")
    st.title("Football edge finder")

    try:
        api_key = str(st.secrets["ODDS_API_KEY"]).strip()
    except (KeyError, FileNotFoundError):
        st.error("No API key yet. Add ODDS_API_KEY in this app's Secrets.")
        return

    sport = st.radio("League", list(SPORTS), horizontal=True)
    market_key = BETS[st.radio("Bet type", list(BETS), horizontal=True)]
    only_edges = st.toggle("Only show flagged games")

    try:
        games, left, fetched = get_games(SPORTS[sport], market_key, api_key)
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
        bets = rate_game(game, market_key)
        if only_edges and not any(is_flagged(b) for b in bets):
            continue
        show_game(game, bets, market_key)
        shown += 1
    if not shown:
        st.info("Nothing flagged right now. Passing is fine." if only_edges and upcoming
                else "No upcoming games with odds right now.")

    st.caption(
        f"Odds from {fetched.astimezone(MY_TIME):%I:%M %p} Central, refreshed at most hourly. "
        f"API requests left: {left or 'unknown'}. "
        "Green means the price beats the other books' average, not that the bet will win. "
        "Check the price and the injury news before betting."
    )


main()
