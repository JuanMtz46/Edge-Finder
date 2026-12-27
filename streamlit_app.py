"""
Football edge finder: a small web page for NFL and college odds.

Covers moneylines, spreads and totals. For each bet it strips out the book's
cut (the "vig") from Pinnacle's price to get the fair chance, then flags any
other book that pays more than it should. Spreads and totals are only compared at the same number.

NFL games also show a warning when a quarterback is on the injury report.

The API key does NOT go in this file. It goes in the Streamlit app's
Secrets box, on one line:  ODDS_API_KEY = "your key"
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import streamlit as st

SPORTS = {"NFL": "americanfootball_nfl", "College": "americanfootball_ncaaf"}
BETS = {"Moneyline": "h2h", "Spread": "spreads", "Total": "totals"}
# Ten books cost one request per load. An eleventh would double the cost.
BOOKS = ["pinnacle", "draftkings", "fanduel", "betmgm", "betrivers",
         "hardrockbet", "bovada", "betonlineag", "lowvig", "novig"]
# The book that sets the fair number: the first of these with a price on the game.
SHARP_BOOKS = ["pinnacle", "lowvig", "betonlineag"]
MIN_EDGE = 0.02        # flag a price when it beats fair value by 2% or more
INJURY_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"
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
    """Every book's offer on one side: point, price, and the other side's price."""
    offers = []
    for book in game.get("bookmakers", []):
        for market in book["markets"]:
            if market["key"] != market_key or len(market["outcomes"]) != 2:
                continue
            mine = [o for o in market["outcomes"] if o["name"] == side]
            other = [o for o in market["outcomes"] if o["name"] != side]
            if len(mine) == 1:
                offers.append({"key": book["key"], "book": book["title"], "point": mine[0].get("point"),
                               "price": mine[0]["price"], "other": other[0]["price"]})
    return offers


def find_sharp(offers):
    """The sharpest book's offer, or None if no sharp book has a price."""
    for key in SHARP_BOOKS:
        for offer in offers:
            if offer["key"] == key:
                return offer
    return None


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
        sharp = find_sharp(offers)
        # Pinnacle only sets the fair number. It isn't shown as a place to bet.
        offers = [o for o in offers if o["key"] != "pinnacle"]
        if not offers:
            continue
        same = [o for o in offers if sharp and o["point"] == sharp["point"]]
        if same:
            bet = dict(max(same, key=lambda o: o["price"]))
            bet["fair"] = fair_chance(sharp["price"], sharp["other"])
            bet["edge"] = bet["fair"] * decimal_odds(bet["price"]) - 1
        else:  # nothing at the sharp book's number, so show the usual one, unrated
            usual = Counter(o["point"] for o in offers).most_common(1)[0][0]
            bet = dict(max((o for o in offers if o["point"] == usual),
                           key=lambda o: o["price"]))
            bet["fair"] = bet["edge"] = None
        bet["sharp"] = sharp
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
        "apiKey": _api_key, "bookmakers": ",".join(BOOKS),
        "markets": market_key, "oddsFormat": "american",
    })
    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/?{settings}"
    with urllib.request.urlopen(url, timeout=20) as response:
        left = response.headers.get("x-requests-remaining")
        return json.load(response), left, datetime.now(timezone.utc)


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def start_time(game):
    return parse_time(game["commence_time"])


def find_hurt_qbs(feed, now):
    """{team: [(name, status, date)]} for quarterbacks on the injury report."""
    hurt = {}
    for team in feed["injuries"]:
        for entry in team.get("injuries", []):
            player = entry.get("athlete", {})
            status = entry.get("status", "")
            if player.get("position", {}).get("abbreviation") != "QB":
                continue
            if not status or status.lower() == "active":
                continue
            updated = parse_time(entry["date"]) if entry.get("date") else None
            # Weeks-old news is already old hat to the books, so skip it.
            if updated and now - updated > timedelta(days=21):
                continue
            hurt.setdefault(team["displayName"], []).append(
                (player.get("displayName", "A quarterback"), status, updated))
    return hurt


@st.cache_data(ttl=1800, show_spinner="Checking injuries...")
def get_hurt_qbs():
    """ESPN's free injury feed. It's unofficial, so it could change or stop."""
    request = urllib.request.Request(INJURY_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=15) as response:
        feed = json.load(response)
    if not feed["injuries"]:
        raise ValueError("empty injury feed")
    return find_hurt_qbs(feed, datetime.now(timezone.utc))


# ---------- the page ----------

def show_point(point, market_key):
    if point is None:
        return ""
    return f" {point:g}" if market_key == "totals" else f" {point:+g}"


def show_qb_news(game, hurt_qbs):
    news = []
    for team in (game["away_team"], game["home_team"]):
        for name, status, updated in hurt_qbs.get(team, []):
            when = f", updated {updated.astimezone(MY_TIME):%b %d}" if updated else ""
            news.append(f"{name}, {team}: **{status}**{when}")
    if news:
        st.warning("QB watch: " + "; ".join(news) + ". Check if he's the starter. "
                   "A green price here may just be old, from before the news.")


def show_game(game, bets, market_key, hurt_qbs):
    with st.container(border=True):
        st.markdown(f"**{game['away_team']} at {game['home_team']}**")
        st.caption(f"{start_time(game).astimezone(MY_TIME):%a %b %d, %I:%M %p} Central")
        show_qb_news(game, hurt_qbs)
        if not bets:
            st.write("No odds posted yet.")
        for bet in bets:
            line = (f"{bet['side']}{show_point(bet['point'], market_key)}: "
                    f"**{bet['price']:+}** at {bet['book']}")
            if bet["fair"] is None:
                line += ", not rated"
                if bet["sharp"]:
                    line += (f" ({bet['sharp']['book']} is at"
                             f"{show_point(bet['sharp']['point'], market_key)})")
            else:
                line += f", fair chance {bet['fair']:.0%} by {bet['sharp']['book']}"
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

    hurt_qbs = {}
    injury_note = "QB injury news covers the NFL only. "
    if sport == "NFL":
        try:
            hurt_qbs = get_hurt_qbs()
            injury_note = "QB injury news from ESPN is loaded. "
        except Exception:  # never let the injury feed take the odds down
            st.warning("Couldn't load QB injury news, so check injuries yourself.")
            injury_note = ""

    now = datetime.now(timezone.utc)
    upcoming = sorted((g for g in games if start_time(g) > now), key=start_time)
    shown = 0
    with_pinnacle = sum(any(b["key"] == "pinnacle" and b["markets"]
                            for b in g.get("bookmakers", [])) for g in upcoming)
    for game in upcoming:
        bets = rate_game(game, market_key)
        if only_edges and not any(is_flagged(b) for b in bets):
            continue
        # This week's injury report only speaks to this week's games.
        this_week = start_time(game) - now < timedelta(days=7)
        show_game(game, bets, market_key, hurt_qbs if this_week else {})
        shown += 1
    if not shown:
        st.info("Nothing flagged right now. Passing is fine." if only_edges and upcoming
                else "No upcoming games with odds right now.")

    st.caption(
        f"Odds from {fetched.astimezone(MY_TIME):%I:%M %p} Central, refreshed at most hourly. "
        f"API requests left: {left or 'unknown'}. "
        f"Pinnacle has odds on {with_pinnacle} of {len(upcoming)} games. "
        f"{injury_note}"
        "Green means the price beats the sharp book's fair number, not that the bet will win. "
        "Pinnacle's odds can lag, so a big edge may just be an old price. "
        "Check the price and the injury news before betting."
    )


main()
