"""
Football edge finder: a small web page for NFL and college odds.

Covers moneylines, spreads and totals. For each bet it strips out the book's
cut (the "vig") from Pinnacle's price to get the fair chance, then flags any
other book that pays more than it should. Spreads and totals are only compared at the same number.

NFL games also show a warning when a quarterback is on the injury report.

The API key does NOT go in this file. It goes in the Streamlit app's
Secrets box, on one line:  ODDS_API_KEY = "your key"
"""

import html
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


CHANCE_NAMES = {"h2h": "Win chance", "spreads": "Chance to cover", "totals": "Over or under"}
AWAY_COLOR, HOME_COLOR = "#2f6fb5", "#b5532f"  # used when a team isn't listed below
TEAM_COLORS = {
    "Arizona Cardinals": "#b0063a", "Atlanta Falcons": "#c8102e", "Baltimore Ravens": "#4b2fa0",
    "Buffalo Bills": "#1458b8", "Carolina Panthers": "#0085ca", "Chicago Bears": "#c83803",
    "Cincinnati Bengals": "#fb4f14", "Cleveland Browns": "#e0480a", "Dallas Cowboys": "#2a5aa8",
    "Denver Broncos": "#fb4f14", "Detroit Lions": "#0076b6", "Green Bay Packers": "#d9a400",
    "Houston Texans": "#a71930", "Indianapolis Colts": "#1b5fae", "Jacksonville Jaguars": "#008298",
    "Kansas City Chiefs": "#e31837", "Las Vegas Raiders": "#8c9499", "Los Angeles Chargers": "#0080c6",
    "Los Angeles Rams": "#1f4fc4", "Miami Dolphins": "#008e97", "Minnesota Vikings": "#6a35a8",
    "New England Patriots": "#c60c30", "New Orleans Saints": "#b39a62", "New York Giants": "#2546b0",
    "New York Jets": "#1f8a5c", "Philadelphia Eagles": "#0a7480", "Pittsburgh Steelers": "#e0a100",
    "San Francisco 49ers": "#c01010", "Seattle Seahawks": "#5a9e1c", "Tampa Bay Buccaneers": "#d50a0a",
    "Tennessee Titans": "#4b92db", "Washington Commanders": "#8a2020",
}

STYLE = """<style>
.stApp,[data-testid="stAppViewContainer"]{background:#111a22}
[data-testid="stHeader"]{background:transparent}
.stApp p,.stApp label,.stApp h1,.stApp span{color:#eef2ee}
.block-container{padding:3.5rem 1rem 4rem;max-width:560px}
.ef,.ef *{box-sizing:border-box}
.ef{color:#eef2ee;font-family:"Avenir Next",-apple-system,"Segoe UI",Roboto,sans-serif;font-size:15px;line-height:1.4}
.ef-big{font-family:"Avenir Next Condensed","Roboto Condensed","Arial Narrow",sans-serif;font-weight:700;line-height:1.1}
.ef-title{font-size:32px}
.ef-dim{color:#a9b7bf;font-size:13px}
.ef-board{background:#1c2933;border-radius:14px;padding:14px 16px}
.ef-pick{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:10px 0;border-top:1px solid #31424e}
.ef-pick .ef-big{font-size:20px}
.stApp .ef-edge{background:#35c977;color:#06210f;font-weight:700;border-radius:8px;padding:4px 9px;white-space:nowrap}
.ef-game{background:#1c2933;border-radius:14px;padding:16px;overflow:hidden}
.ef-teams{display:flex;justify-content:space-between;gap:14px;margin-top:6px}
.ef-teams>div{flex:1 1 0;min-width:0}
.ef-teams .ef-big{font-size:21px}
.ef-pct{font-size:40px!important;margin-top:4px}
.ef-r{text-align:right}
.ef-stage{perspective:520px;height:138px;margin:2px 0 8px}
.ef-field{position:relative;height:150px;margin:-22px 6px 0;transform:rotateX(56deg);transform-style:preserve-3d}
.ef-turf{position:absolute;inset:0;display:flex;border:3px solid #eef2ee;overflow:hidden}
.ef-lines{position:absolute;inset:3px;background:repeating-linear-gradient(90deg,transparent 0,transparent calc(10% - 2px),rgba(255,255,255,.5) calc(10% - 2px),rgba(255,255,255,.5) 10%)}
.ef-first{position:absolute;top:0;bottom:0;width:7px;margin-left:-3px;background:#ffd23f}
.ef-front{position:absolute;left:0;right:0;top:100%;height:20px;display:flex;transform-origin:top;transform:rotateX(-90deg)}
.ef-bet{padding:11px 12px;margin-top:8px;border-radius:10px;background:#263641}
.ef-good{background:#17452f}
.ef-row{display:flex;justify-content:space-between;align-items:center;gap:10px}
.ef-row .ef-big{font-size:19px}
.ef-price{font-size:24px!important;white-space:nowrap}
.ef-qb{background:#ffd23f;color:#241c00;border-radius:10px;padding:10px 12px;margin-top:10px;font-size:14px}
</style>"""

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


def draw(markup):
    st.markdown(markup, unsafe_allow_html=True)


def safe(text):
    return html.escape(str(text))


def bet_name(bet, market_key):
    return safe(bet["side"] + show_point(bet["point"], market_key))


def qb_box(game, hurt_qbs):
    news = []
    for team in (game["away_team"], game["home_team"]):
        for name, status, updated in hurt_qbs.get(team, []):
            when = f", updated {updated.astimezone(MY_TIME):%b %d}" if updated else ""
            news.append(f"{safe(name)}, {safe(team)}: <b>{safe(status)}</b>{when}")
    if not news:
        return ""
    return ('<div class="ef-qb"><b>QB watch</b><br>' + "<br>".join(news)
            + "<br>Check if he's the starter. A green price here may just be old, "
              "from before the news.</div>")


def field(game, bets, market_key):
    """A tilted football field. Each side owns as much turf as its fair chance."""
    left = next((b for b in bets if b["side"] in (game["away_team"], "Over")), None)
    right = next((b for b in bets if b["side"] in (game["home_team"], "Under")), None)
    if left and left["fair"] is not None:
        share = left["fair"]
    elif right and right["fair"] is not None:
        share = 1 - right["fair"]
    else:
        return ""
    if market_key == "totals":
        names, colors = ("Over", "Under"), (AWAY_COLOR, HOME_COLOR)
    else:
        names = (game["away_team"], game["home_team"])
        colors = (TEAM_COLORS.get(names[0], AWAY_COLOR), TEAM_COLORS.get(names[1], HOME_COLOR))
    left_pct = round(share * 100)
    halves = (f'<div style="width:{share:.1%};background:{colors[0]}"></div>'
              f'<div style="flex:1;background:{colors[1]}"></div>')
    dark = halves.replace('"></div>', ';filter:brightness(.55)"></div>')
    label = f"{names[0]} {left_pct}%, {names[1]} {100 - left_pct}%"
    return (
        f'<div class="ef-dim" style="margin-top:10px">{CHANCE_NAMES[market_key]}</div>'
        f'<div class="ef-teams"><div class="ef-big ef-pct">{left_pct}%</div>'
        f'<div class="ef-big ef-pct ef-r">{100 - left_pct}%</div></div>'
        f'<div class="ef-stage" role="img" aria-label="{safe(label)}"><div class="ef-field">'
        f'<div class="ef-turf">{halves}</div><div class="ef-lines"></div>'
        f'<div class="ef-first" style="left:{share:.1%}"></div>'
        f'<div class="ef-front">{dark}</div></div></div>')


def bet_row(bet, market_key):
    needs = 1 / decimal_odds(bet["price"])
    if bet["fair"] is None:
        detail = "Not rated"
        if bet["sharp"]:
            detail += (f", {safe(bet['sharp']['book'])} is at"
                       f"{show_point(bet['sharp']['point'], market_key)}")
    else:
        detail = (f"Needs {needs:.1%} to break even. "
                  f"Fair chance {bet['fair']:.1%} by {safe(bet['sharp']['book'])}")
    better = ""
    if bet["better"]:
        top = bet["better"]
        better = (f'<div class="ef-dim">Better number, not rated:'
                  f'{show_point(top["point"], market_key)} ({top["price"]:+}) '
                  f'at {safe(top["book"])}</div>')
    good = is_flagged(bet)
    badge = f'<span class="ef-edge">{bet["edge"]:+.1%} edge</span>' if good else ""
    return (
        f'<div class="ef-bet{" ef-good" if good else ""}">'
        f'<div class="ef-row"><div class="ef-big">{bet_name(bet, market_key)}</div>'
        f'<div class="ef-big ef-price">{bet["price"]:+}</div></div>'
        f'<div class="ef-row"><div>{safe(bet["book"])}</div>{badge}</div>'
        f'<div class="ef-dim">{detail}</div>{better}</div>')


def show_game(game, bets, market_key, hurt_qbs):
    when = f"{start_time(game).astimezone(MY_TIME):%a %b %d, %I:%M %p} Central"
    rows = "".join(bet_row(b, market_key) for b in bets)
    draw('<div class="ef ef-game">'
         f'<div class="ef-dim">{when}</div>'
         f'<div class="ef-teams"><div class="ef-big">{safe(game["away_team"])}</div>'
         f'<div class="ef-big ef-r">{safe(game["home_team"])}</div></div>'
         + field(game, bets, market_key)
         + (rows or '<div class="ef-bet">No odds posted yet.</div>')
         + qb_box(game, hurt_qbs) + "</div>")


def show_board(rated, market_key):
    """The three best flagged prices, biggest edge first."""
    picks = [(b, qbs and any(qbs.get(t) for t in (g["away_team"], g["home_team"])), g)
             for g, bets, qbs in rated for b in bets if is_flagged(b)]
    picks.sort(key=lambda p: -p[0]["edge"])
    rows = ""
    for bet, qb_news, game in picks[:3]:
        note = f'{safe(game["away_team"])} at {safe(game["home_team"])}, ' if market_key == "totals" else ""
        rows += (
            f'<div class="ef-pick"><div><div class="ef-big">{bet_name(bet, market_key)} '
            f'{bet["price"]:+}</div><div class="ef-dim">{note}{safe(bet["book"])}'
            f'{", QB on injury report" if qb_news else ""}</div></div>'
            f'<span class="ef-edge">{bet["edge"]:+.1%}</span></div>')
    if not rows:
        rows = '<div class="ef-pick">No good prices right now. Passing is fine.</div>'
    count = f"{len(picks)} flagged" if picks else ""
    draw('<div class="ef ef-board"><div class="ef-row" style="padding-bottom:10px">'
         f'<div class="ef-big" style="font-size:22px">Best prices right now</div>'
         f'<div class="ef-dim">{count}</div></div>{rows}</div>')


def main():
    st.set_page_config(page_title="Football edge finder", page_icon="🏈")
    draw(STYLE)
    draw('<div class="ef ef-big ef-title">Football edge finder</div>')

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
    rated = []
    for game in upcoming:
        # This week's injury report only speaks to this week's games.
        this_week = start_time(game) - now < timedelta(days=7)
        rated.append((game, rate_game(game, market_key), hurt_qbs if this_week else {}))
    if rated:
        show_board(rated, market_key)
    for game, bets, qbs in rated:
        if only_edges and not any(is_flagged(b) for b in bets):
            continue
        show_game(game, bets, market_key, qbs)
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
