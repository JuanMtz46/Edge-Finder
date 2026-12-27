"""
Edge finder: a small web page for football, basketball, UFC, soccer and hockey odds.

Covers moneylines, spreads and totals. For each bet it strips out the book's
cut (the "vig") from Pinnacle's price to get the fair chance, then flags any
other book that pays more than it should. Spreads and totals are only compared at the same number.

Soccer moneylines have three sides, because a draw is its own bet.
NFL games also show a warning when a quarterback is on the injury report.

The API key does NOT go in this file. It goes in the Streamlit app's
Secrets box, on one line:  ODDS_API_KEY = "your key"
"""

import html
import json
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import streamlit as st

SPORTS = {
    "Football": {"NFL": "americanfootball_nfl", "College": "americanfootball_ncaaf"},
    "Basketball": {"NBA": "basketball_nba", "College": "basketball_ncaab"},
    "UFC": {"UFC and MMA": "mma_mixed_martial_arts"},
    "Soccer": {"Premier League": "soccer_epl", "Champions League": "soccer_uefa_champs_league",
               "La Liga": "soccer_spain_la_liga", "Serie A": "soccer_italy_serie_a",
               "Bundesliga": "soccer_germany_bundesliga", "Liga MX": "soccer_mexico_ligamx",
               "MLS": "soccer_usa_mls"},
    "Hockey": {"NHL": "icehockey_nhl"},
}
BETS = {"Moneyline": "h2h", "Spread": "spreads", "Total": "totals"}
# Player props cost one request per game per stat.
PROPS = {
    "NFL": {"Passing yards": "player_pass_yds", "Passing TDs": "player_pass_tds",
            "Rushing yards": "player_rush_yds", "Receiving yards": "player_reception_yds",
            "Receptions": "player_receptions"},
    "NBA": {"Points": "player_points", "Rebounds": "player_rebounds", "Assists": "player_assists",
            "Threes": "player_threes", "Pts + reb + ast": "player_points_rebounds_assists"},
}
SCAN_SIZES = {"Next 2 games": 2, "Next 4 games": 4, "Next 8 games": 8, "All games": 16}
# Ten books cost one request per load. An eleventh would double the cost.
BOOKS = ["pinnacle", "draftkings", "fanduel", "betmgm", "betrivers",
         "hardrockbet", "bovada", "betonlineag", "lowvig", "novig"]
# The book that sets the fair number: the first of these with a price on the game.
SHARP_BOOKS = ["pinnacle", "lowvig", "betonlineag"]
MIN_EDGE = 0.02        # flag a price when it beats fair value by 2% or more
PROP_EDGE = 0.03       # props need a bit more, since the fair number is rougher
PROP_BOOKS = 3         # other books needed when Pinnacle has no price on a prop
BIG_EDGE = 0.08        # this big usually means an old price, so say to check it
LONG_SHOT = 0.20       # under this chance, a tiny gap makes the edge look huge
ICONS = {"Home": "🏠", "Football": "🏈", "Basketball": "🏀", "UFC": "🥊", "Soccer": "⚽", "Hockey": "🏒"}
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

TEAM_CODES = dict(zip(TEAM_COLORS, (
    "ARI ATL BAL BUF CAR CHI CIN CLE DAL DEN DET GB HOU IND JAX KC LV LAC LAR MIA MIN "
    "NE NO NYG NYJ PHI PIT SF SEA TB TEN WAS").split()))
# NBA, then NHL: name, letters, color
for row in """
Atlanta Hawks,ATL,d9303a|Boston Celtics,BOS,0a8a45|Brooklyn Nets,BKN,59636b|Charlotte Hornets,CHA,14808f
Chicago Bulls,CHI,ce1141|Cleveland Cavaliers,CLE,8a1538|Dallas Mavericks,DAL,1267b8|Denver Nuggets,DEN,2a5590
Detroit Pistons,DET,c8102e|Golden State Warriors,GSW,2450a4|Houston Rockets,HOU,ce1141|Indiana Pacers,IND,e0a21a
Los Angeles Clippers,LAC,c8102e|Los Angeles Lakers,LAL,6a35a0|Memphis Grizzlies,MEM,5d76a9|Miami Heat,MIA,a81d3a
Milwaukee Bucks,MIL,1a6b3c|Minnesota Timberwolves,MIN,2f6690|New Orleans Pelicans,NOP,2a4d7c|New York Knicks,NYK,f58426
Oklahoma City Thunder,OKC,0a84c6|Orlando Magic,ORL,0a7ac0|Philadelphia 76ers,PHI,1a62b0|Phoenix Suns,PHX,e56020
Portland Trail Blazers,POR,d5333a|Sacramento Kings,SAC,6b3a94|San Antonio Spurs,SAS,8d979d|Toronto Raptors,TOR,ce1141
Utah Jazz,UTA,6b4aa0|Washington Wizards,WAS,2a5088
Anaheim Ducks,ANA,f47a38|Boston Bruins,BOS,e5a50f|Buffalo Sabres,BUF,1f55a5|Calgary Flames,CGY,d2001c
Carolina Hurricanes,CAR,cc1a1a|Chicago Blackhawks,CHI,cf0a2c|Colorado Avalanche,COL,80294a|Columbus Blue Jackets,CBJ,2a5088
Dallas Stars,DAL,0a7a4c|Detroit Red Wings,DET,ce1126|Edmonton Oilers,EDM,f0581a|Florida Panthers,FLA,b9203a
Los Angeles Kings,LAK,7d868c|Minnesota Wild,MIN,1f6a47|Montreal Canadiens,MTL,af1e2d|Nashville Predators,NSH,e5a50f
New Jersey Devils,NJD,ce1126|New York Islanders,NYI,1a64ad|New York Rangers,NYR,1f4fb0|Ottawa Senators,OTT,c52032
Philadelphia Flyers,PHI,f0501a|Pittsburgh Penguins,PIT,d9a200|San Jose Sharks,SJS,0a7580|Seattle Kraken,SEA,3a8fa0
St Louis Blues,STL,1f56b5|Tampa Bay Lightning,TBL,1f5ab0|Toronto Maple Leafs,TOR,1f55a5|Utah Mammoth,UTA,5a9ac8
Vancouver Canucks,VAN,1a6a8a|Vegas Golden Knights,VGK,b4975a|Washington Capitals,WSH,c8102e|Winnipeg Jets,WPG,2a5a94
""".strip().replace("\n", "|").split("|"):
    team_name, letters, shade = row.split(",")
    TEAM_CODES[team_name], TEAM_COLORS[team_name] = letters, "#" + shade
DRAW_COLOR = "#6c7a84"

STYLE = """<style>
.stApp{background:#0d151c}
[data-testid="stAppViewContainer"]{background:transparent;position:relative;z-index:1}
.stApp::before{content:"";position:fixed;inset:0;z-index:0;pointer-events:none;background:
radial-gradient(circle at 8% 9%,rgba(255,246,205,.50) 0,rgba(255,246,205,.16) 9%,transparent 30%),
radial-gradient(circle at 92% 9%,rgba(255,246,205,.50) 0,rgba(255,246,205,.16) 9%,transparent 30%),
radial-gradient(circle at 2% 40%,rgba(120,175,225,.26) 0,transparent 24%),
radial-gradient(circle at 98% 46%,rgba(120,175,225,.26) 0,transparent 24%),
radial-gradient(ellipse 95% 30% at 50% 104%,rgba(52,160,84,.62) 0,rgba(36,110,60,.28) 50%,transparent 100%),
linear-gradient(#0a1119 0,#16283a 45%,#101d28 75%,#0d1f19 100%)}
.stApp::after{content:"";position:fixed;left:0;right:0;top:22%;bottom:20%;z-index:0;pointer-events:none;opacity:.32;background:
radial-gradient(circle,#ffe9b0 0 1.3px,transparent 2.6px) 0 0/31px 23px,
radial-gradient(circle,#a9cdf0 0 1.2px,transparent 2.4px) 13px 9px/43px 29px,
radial-gradient(circle,#ffffff 0 1px,transparent 2.2px) 7px 17px/59px 37px;-webkit-mask-image:linear-gradient(transparent,#000 30%,#000 70%,transparent);mask-image:linear-gradient(transparent,#000 30%,#000 70%,transparent)}
[data-testid="stHeader"]{background:transparent}
.stApp p,.stApp label,.stApp h1,.stApp span{color:#eef2ee}
.block-container{padding:3.5rem 1rem 4rem;max-width:560px}
.ef,.ef *{box-sizing:border-box}
.ef{color:#eef2ee;font-family:"Avenir Next",-apple-system,"Segoe UI",Roboto,sans-serif;font-size:15px;line-height:1.4}
.ef-big{font-family:"Avenir Next Condensed","Roboto Condensed","Arial Narrow",sans-serif;font-weight:700;line-height:1.1}
.ef-hero{position:relative;height:228px;border-radius:18px;overflow:hidden;background:linear-gradient(#0a1420,#1d3a52 62%,#2b5570 66%)}
.ef-beam{position:absolute;top:-30px;width:150px;height:260px;background:linear-gradient(rgba(255,250,220,.38),rgba(255,250,220,0) 85%);clip-path:polygon(44% 0,56% 0,100% 100%,0 100%)}
.ef-lamps{position:absolute;top:12px;width:58px;height:14px;border-radius:4px;background:radial-gradient(circle at 7px 7px,#fffdf0 0 4px,transparent 5px) 0 0/14.5px 14px,#33424d;box-shadow:0 0 22px 5px rgba(255,248,205,.5)}
.ef-ground{position:absolute;left:0;right:0;bottom:0;height:88px;perspective:190px;overflow:hidden}
.ef-grass{position:absolute;left:-45%;right:-45%;top:0;height:210px;transform-origin:top;transform:rotateX(58deg);background:repeating-linear-gradient(90deg,transparent 0 47px,rgba(255,255,255,.75) 47px 50px),repeating-linear-gradient(90deg,#2c8a47 0 50px,#257a3d 50px 100px)}
.ef-word{position:absolute;left:20px;text-transform:uppercase}
.ef-kicker{top:36px;font-size:21px;color:#eef2ee;text-shadow:0 2px 6px rgba(0,0,0,.7)}
.ef-name{top:58px;font-size:70px;line-height:.93!important;font-weight:800!important;color:#ffd23f;text-shadow:1px 1px 0 #c99700,2px 2px 0 #c99700,3px 3px 0 #8f6a00,4px 4px 0 #8f6a00,5px 5px 0 #8f6a00,6px 6px 0 #8f6a00,7px 7px 0 #8f6a00,10px 14px 14px rgba(0,0,0,.6)}
.ef-ball{position:absolute;right:20px;top:52px;width:104px;height:64px;transform:rotate(-32deg);filter:drop-shadow(8px 16px 9px rgba(0,0,0,.5));animation:ef-float 5s ease-in-out infinite}
.ef-skin{position:absolute;inset:0;clip-path:ellipse(50% 50%);clip-path:path("M0 32Q22 0 52 0Q82 0 104 32Q82 64 52 64Q22 64 0 32Z");background:radial-gradient(ellipse at 42% 22%,#d98a50 0,#9c4f22 42%,#4a200b 95%)}
.ef-band{position:absolute;top:0;bottom:0;width:7px;background:#eef2ee;opacity:.9}
.ef-lace{position:absolute;left:34px;top:15px;width:36px;height:12px;background:linear-gradient(#fff,#fff) 0 50%/100% 3px no-repeat,repeating-linear-gradient(90deg,#fff 0 3px,transparent 3px 8.25px)}
@media (max-width:380px){.ef-teams .ef-team>.ef-big{font-size:14px}.ef-teams .ef-badge{width:30px;height:30px;font-size:10px}.ef-teams .ef-team{gap:6px}.ef-name{font-size:54px;top:64px}.ef-ball{width:104px;right:4px;top:48px;scale:.76}}
@keyframes ef-float{50%{transform:translateY(-7px) rotate(-26deg)}}
.ef-grass.s-basketball{background:linear-gradient(#fff,#fff) 50% 0/4px 100% no-repeat,repeating-linear-gradient(90deg,#c98a4b 0 14px,#bf7f41 14px 28px)}
.ef-grass.s-hockey{background:linear-gradient(#c8203a,#c8203a) 50% 0/7px 100% no-repeat,linear-gradient(#2a62b8,#2a62b8) 34% 0/9px 100% no-repeat,linear-gradient(#2a62b8,#2a62b8) 66% 0/9px 100% no-repeat,linear-gradient(90deg,#c9dde8,#eaf4f8,#c9dde8)}
.ef-grass.s-ufc{background:repeating-linear-gradient(90deg,transparent 0 58px,rgba(0,0,0,.18) 58px 60px),linear-gradient(#77828a,#a7b0b5)}
.ef-grass.s-soccer{background:linear-gradient(#fff,#fff) 50% 0/4px 100% no-repeat,repeating-linear-gradient(90deg,#2c8a47 0 40px,#257a3d 40px 80px)}
.ef-round{width:78px;height:78px;right:28px;border-radius:50%;overflow:visible}
.ef-round>div{position:absolute;inset:0;border-radius:50%;overflow:hidden}
.ef-hoop{background:linear-gradient(#2a1408,#2a1408) 50% 0/3px 100% no-repeat,linear-gradient(#2a1408,#2a1408) 0 50%/100% 3px no-repeat,radial-gradient(circle at -22% 50%,transparent 0 39px,#2a1408 39px 42px,transparent 42px),radial-gradient(circle at 122% 50%,transparent 0 39px,#2a1408 39px 42px,transparent 42px),#e07a2c}
.ef-shine{background:radial-gradient(circle at 34% 26%,rgba(255,255,255,.5) 0,transparent 38%),radial-gradient(circle at 40% 36%,transparent 45%,rgba(0,0,0,.55) 100%)}
.ef-kick{background:#f3f5f4}
.ef-patch{position:absolute;width:25px;height:25px;background:#1b2227;clip-path:polygon(50% 0,100% 38%,81% 100%,19% 100%,0 38%)}
.ef-puck{height:62px;width:96px}
.ef-puck>div{position:absolute;left:0;width:96px;height:38px;border-radius:50%}
.ef-cage{height:78px;width:78px;right:24px;top:42px}
.ef-cage>div{position:absolute;clip-path:polygon(30% 0,70% 0,100% 30%,100% 70%,70% 100%,30% 100%,0 70%,0 30%)}
.ef-lines.ef-mid{background:linear-gradient(rgba(255,255,255,.6),rgba(255,255,255,.6)) 50% 0/3px 100% no-repeat,radial-gradient(circle at 50% 50%,transparent 0 33px,rgba(255,255,255,.6) 34px 36px,transparent 37px)}
.ef-lines.ef-ring{background:radial-gradient(circle at 50% 50%,transparent 0 56px,rgba(255,255,255,.6) 57px 59px,transparent 60px)}
.ef-lines.ef-ice{background:linear-gradient(rgba(255,255,255,.6),rgba(255,255,255,.6)) 34% 0/4px 100% no-repeat,linear-gradient(rgba(255,255,255,.6),rgba(255,255,255,.6)) 66% 0/4px 100% no-repeat,radial-gradient(circle at 50% 50%,transparent 0 33px,rgba(255,255,255,.6) 34px 36px,transparent 37px)}
.ef-three .ef-pct{font-size:32px!important}
.ef-mid-col{text-align:center}
.st-key-nav,.st-key-nav>[data-testid="stVerticalBlock"]{display:grid!important;grid-template-columns:repeat(3,minmax(0,1fr))!important;gap:12px 10px!important;width:100%!important}
.st-key-nav:has(>[data-testid="stVerticalBlock"]){display:block!important}
.st-key-league,.st-key-league>[data-testid="stVerticalBlock"],.st-key-bet,.st-key-bet>[data-testid="stVerticalBlock"],.st-key-game,.st-key-game>[data-testid="stVerticalBlock"],.st-key-stat,.st-key-stat>[data-testid="stVerticalBlock"],.st-key-size,.st-key-size>[data-testid="stVerticalBlock"]{display:flex!important;flex-flow:row wrap!important;gap:8px!important;width:100%!important}
.st-key-league:has(>[data-testid="stVerticalBlock"]),.st-key-bet:has(>[data-testid="stVerticalBlock"]),.st-key-game:has(>[data-testid="stVerticalBlock"]),.st-key-stat:has(>[data-testid="stVerticalBlock"]),.st-key-size:has(>[data-testid="stVerticalBlock"]){display:block!important}
[class*="st-key-nav-"],[class*="st-key-nav-"] div,[class*="st-key-nav-"] button{width:100%!important;min-width:0!important}
[class*="st-key-league-"],[class*="st-key-league-"] div,[class*="st-key-bet-"],[class*="st-key-bet-"] div,[class*="st-key-game-"],[class*="st-key-game-"] div,[class*="st-key-stat-"],[class*="st-key-stat-"] div,[class*="st-key-size-"],[class*="st-key-size-"] div{width:auto!important;flex:0 0 auto!important}
[class*="st-key-nav-"] button{min-height:86px;padding:8px 4px;border-radius:14px;background:#1c2933;border:1px solid #3a4d5a;box-shadow:inset 0 2px 0 rgba(255,255,255,.12),0 5px 0 #0a1117}
.stApp [class*="st-key-nav-"] button p{word-spacing:100vw;text-align:center;font-size:14px;line-height:1.45;color:#eef2ee;overflow:hidden}
.stApp [class*="st-key-nav-"] button p::first-line{font-size:33px;line-height:1.25}
[class*="st-key-league-"] button,[class*="st-key-bet-"] button,[class*="st-key-game-"] button,[class*="st-key-stat-"] button,[class*="st-key-size-"] button{min-height:42px;padding:6px 15px;border-radius:999px;background:#1c2933;border:1px solid #3a4d5a}
.stApp [class*="st-key-league-"] button p,.stApp [class*="st-key-bet-"] button p,.stApp [class*="st-key-game-"] button p,.stApp [class*="st-key-stat-"] button p,.stApp [class*="st-key-size-"] button p{font-size:14px;color:#eef2ee;white-space:nowrap}
[class*="st-key-scan"],[class*="st-key-scan"] div,[class*="st-key-scan"] button{width:100%!important}
[class*="st-key-scan"] button{min-height:52px;background:#35c977;border:0;border-radius:14px;box-shadow:0 5px 0 #1a7a45}
.stApp [class*="st-key-scan"] button p{color:#06210f;font-weight:700;font-size:17px}
.stApp .ef-edge.ef-check{background:#ffd23f;color:#241c00}
.ef-warn{background:#413914}
.ef-icon{flex:none;width:38px;font-size:28px;line-height:1;text-align:center}
@media (prefers-reduced-motion:reduce){.ef-ball{animation:none}}
.ef-dim{color:#a9b7bf;font-size:13px}
.ef-board{background:#1c2933;border-radius:14px;padding:14px 16px}
.ef-pick{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:10px 0;border-top:1px solid #31424e}
.ef-pick .ef-big{font-size:20px}
.stApp .ef-edge{background:#35c977;color:#06210f;font-weight:700;border-radius:8px;padding:4px 9px;white-space:nowrap}
.ef-game{background:#1c2933;border-radius:14px;padding:16px;overflow:hidden}
.ef-teams{display:flex;justify-content:space-between;gap:14px;margin-top:6px}
.ef-teams>div{flex:1 1 0;min-width:0}
.ef-teams .ef-big{font-size:18px}
.ef-team{display:flex;align-items:center;gap:9px;min-width:0}
.ef-team.ef-r{justify-content:flex-end}
.ef-team>.ef-big{min-width:0;overflow-wrap:anywhere}
.ef-badge{flex:none;width:38px;height:38px;border-radius:50%;display:flex;align-items:center;justify-content:center;font:800 12px/1 "Avenir Next Condensed","Roboto Condensed","Arial Narrow",sans-serif;border:2px solid rgba(255,255,255,.55);box-shadow:inset 0 6px 7px rgba(255,255,255,.28),inset 0 -7px 8px rgba(0,0,0,.3),0 4px 0 rgba(0,0,0,.42),0 7px 8px rgba(0,0,0,.35)}
.ef-bet .ef-badge{width:32px;height:32px;font-size:10px}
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

BALLS = {
    "Football": '<div class="ef-ball"><div class="ef-skin"><div class="ef-band" style="left:17px"></div>'
                '<div class="ef-band" style="right:17px"></div></div><div class="ef-lace"></div></div>',
    "Basketball": '<div class="ef-ball ef-round"><div class="ef-hoop"></div><div class="ef-shine"></div></div>',
    "Soccer": '<div class="ef-ball ef-round"><div class="ef-kick">' + "".join(
        f'<div class="ef-patch" style="left:{x}px;top:{y}px;transform:rotate({turn}deg)"></div>'
        for x, y, turn in ((27, 26, 0), (27, -12, 180), (61, 13, 250), (49, 56, 325), (5, 56, 35), (-8, 13, 110))
    ) + '</div><div class="ef-shine"></div></div>',
    "Hockey": '<div class="ef-ball ef-puck"><div style="top:22px;background:#07090b"></div>'
              '<div style="top:19px;height:22px;border-radius:0;background:linear-gradient(90deg,#07090b,#3a4248 45%,#07090b)"></div>'
              '<div style="top:0;background:radial-gradient(ellipse at 35% 30%,#5a646b,#20272c 70%)"></div></div>',
    "UFC": '<div class="ef-ball ef-cage"><div style="inset:6px -6px -6px 6px;background:#5a1016"></div>'
           '<div style="inset:0;background:linear-gradient(135deg,#ff6a5c,#b3141f)"></div>'
           '<div style="inset:9px;background:linear-gradient(#232c33,#11171c)"></div>'
           '<div class="ef-big" style="inset:0;display:flex;align-items:center;justify-content:center;font-size:34px">VS</div></div>',
}
FLOOR_LINES = {"Basketball": " ef-mid", "Soccer": " ef-mid", "UFC": " ef-ring", "Hockey": " ef-ice"}


def header(sport):
    title = "All sports" if sport == "Home" else sport
    return (
        f'<div class="ef ef-hero" role="heading" aria-level="1" aria-label="{title} edge finder">'
        '<div class="ef-beam" style="left:-22px;transform:rotate(-14deg)"></div>'
        '<div class="ef-beam" style="right:-22px;transform:rotate(14deg)"></div>'
        '<div class="ef-lamps" style="left:18px"></div><div class="ef-lamps" style="right:18px"></div>'
        f'<div class="ef-ground"><div class="ef-grass s-{sport.lower()}"></div></div>'
        f'<div class="ef-big ef-word ef-kicker">{title}</div>'
        '<div class="ef-big ef-word ef-name">Edge<br>Finder</div>'
        f'{BALLS.get(sport, BALLS["Football"])}</div>')


# ---------- the math ----------

def decimal_odds(american):
    """Total paid back per $1 bet: +130 -> 2.30, -150 -> 1.67."""
    return 1 + (american / 100 if american > 0 else 100 / -american)


def fair_chance(price, other_prices):
    """One side's chance at one book, with the book's cut removed."""
    raw = 1 / decimal_odds(price)
    return raw / (raw + sum(1 / decimal_odds(p) for p in other_prices))


def list_sides(game, market_key, sport):
    if market_key == "totals":
        return ["Over", "Under"]
    if market_key == "h2h" and sport == "Soccer":
        return [game["away_team"], "Draw", game["home_team"]]
    return [game["away_team"], game["home_team"]]


def read_side(game, market_key, side, sides):
    """Every book's offer on one side: point, price, and the other sides' prices."""
    offers = []
    for book in game.get("bookmakers", []):
        for market in book["markets"]:
            names = sorted(o["name"] for o in market["outcomes"])
            # Skip a book whose bet has different sides: it isn't the same bet.
            if market["key"] != market_key or names != sorted(sides):
                continue
            mine = next(o for o in market["outcomes"] if o["name"] == side)
            offers.append({"key": book["key"], "book": book["title"],
                           "point": mine.get("point"), "price": mine["price"],
                           "others": [o["price"] for o in market["outcomes"] if o is not mine]})
    return offers


def find_sharp(offers):
    """The sharpest book's offer, or None if no sharp book has a price."""
    for key in SHARP_BOOKS:
        for offer in offers:
            if offer["key"] == key:
                return offer
    return None


def is_flagged(bet):
    return bet["edge"] is not None and bet["edge"] >= bet.get("floor", MIN_EDGE)


def warning_for(bet):
    """Why a flagged price needs a second look, or an empty string."""
    if bet["fair"] < LONG_SHOT:
        return "Long shot. The edge looks big because the chance is small."
    if bet["edge"] >= BIG_EDGE:
        return "Too big to trust yet. Check the live price first."
    return ""


def rate_game(game, market_key, sport):
    """One rated bet for each side of the game."""
    sides = list_sides(game, market_key, sport)
    bets = []
    for side in sides:
        offers = read_side(game, market_key, side, sides)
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
            bet["fair"] = fair_chance(sharp["price"], sharp["others"])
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


def read_props(event, stat_key):
    """{player: [offers]}: each book's Over and Under price at its number."""
    players = {}
    for book in event.get("bookmakers", []):
        for market in book["markets"]:
            if market["key"] != stat_key:
                continue
            pairs = {}
            for o in market["outcomes"]:
                if o["name"] in ("Over", "Under") and o.get("description") and o.get("point") is not None:
                    pairs.setdefault((o["description"], o["point"]), {})[o["name"]] = o["price"]
            for (player, point), prices in pairs.items():
                if len(prices) == 2:  # both sides are needed to remove the book's cut
                    players.setdefault(player, []).append(
                        {"key": book["key"], "book": book["title"], "point": point, **prices})
    return players


def rate_prop(offers):
    """The best Over and the best Under for one player."""
    pinnacle = next((o for o in offers if o["key"] == "pinnacle"), None)
    offers = [o for o in offers if o["key"] != "pinnacle"]
    if not offers:
        return []
    points = [o["point"] for o in offers]
    point = Counter(points).most_common(1)[0][0]
    if pinnacle and pinnacle["point"] in points:
        point = pinnacle["point"]
    same = [o for o in offers if o["point"] == point]
    bets = []
    for side, other, good in (("Over", "Under", -1), ("Under", "Over", 1)):
        best = max(same, key=lambda o: o[side])
        # Judge the best price against the other books, never against itself.
        judges = [o for o in same if o["key"] != best["key"]]
        fair = edge = sharp = None
        if pinnacle and pinnacle["point"] == point:
            judges, sharp = [pinnacle], {"book": "Pinnacle", "point": point}
        elif len(judges) >= PROP_BOOKS:
            sharp = {"book": f"the average of {len(judges)} other books", "point": point}
        if sharp:
            fair = sum(fair_chance(o[side], [o[other]]) for o in judges) / len(judges)
            edge = fair * decimal_odds(best[side]) - 1
        top = max(offers, key=lambda o: (good * o["point"], o[side]))
        better = None
        if good * top["point"] > good * point:
            better = {"point": top["point"], "price": top[side], "book": top["book"]}
        bets.append({"side": side, "point": point, "price": best[side], "book": best["book"],
                     "fair": fair, "edge": edge, "sharp": sharp, "better": better,
                     "floor": PROP_EDGE})
    return bets


# ---------- getting the odds ----------

def ask(path, **settings):
    """One call to the odds service: the answer and how many requests are left."""
    url = f"https://api.the-odds-api.com/v4/sports/{path}?{urllib.parse.urlencode(settings)}"
    with urllib.request.urlopen(url, timeout=20) as response:
        return json.load(response), response.headers.get("x-requests-remaining")


@st.cache_data(ttl=3600, show_spinner="Getting games...")
def get_schedule(sport_key, _api_key):
    """The list of games. The odds service doesn't charge for this one."""
    return ask(f"{sport_key}/events", apiKey=_api_key)[0]


@st.cache_resource
def saved_props():
    """Props already paid for, so looking at them again is free."""
    return {}


def load_props(league, event_id, stat_keys, api_key):
    """Fetch one game's props. Each stat that has prices costs one request."""
    sport_key = next(x[league] for x in SPORTS.values() if league in x)
    event, left = ask(f"{sport_key}/events/{event_id}/odds", apiKey=api_key,
                      bookmakers=",".join(BOOKS), markets=",".join(stat_keys), oddsFormat="american")
    saved, now = saved_props(), datetime.now(timezone.utc)
    for key in [k for k, v in saved.items() if now - v["time"] > timedelta(hours=1)]:
        saved.pop(key, None)
    for stat_key in stat_keys:
        saved[event_id, stat_key] = {"event": event, "left": left, "time": now, "league": league}


def fresh_props(event_id, stat_key):
    """Saved props from the last 30 minutes, or None."""
    have = saved_props().get((event_id, stat_key))
    if have and datetime.now(timezone.utc) - have["time"] <= timedelta(minutes=30):
        return have
    return None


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


def explain(error):
    """Turn a failed call to the odds service into a plain message."""
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 401:
            st.error("Key refused. Check it's right and has requests left.")
        else:
            st.error(f"The odds service returned error {error.code}. Try again later.")
    else:
        st.error("Couldn't reach the odds service. Try again in a minute.")


def choose(group, options, state_key):
    """A row of buttons that remembers which one was tapped."""
    def pick(option):
        st.session_state[state_key] = option
    with st.container(key=group):
        for number, option in enumerate(options):
            label = f"{ICONS[option]} {option}" if group == "nav" else option
            st.button(label, key=f"{group}-{number}", on_click=pick, args=(option,))


def light_up(group, options, chosen):
    """Styling that turns the chosen button gold."""
    button = f".st-key-{group}-{list(options).index(chosen)} button"
    raised = "box-shadow:inset 0 2px 0 rgba(255,255,255,.5),0 5px 0 #8f6a00!important;" if group == "nav" else ""
    return (f"{button}{{background:#ffd23f!important;border-color:#ffd23f!important;{raised}}}"
            f".stApp {button} p{{color:#241c00!important;font-weight:700}}")


def draw(markup):
    st.markdown(markup, unsafe_allow_html=True)


def safe(text):
    return html.escape(str(text))


def plain(team):
    """Match names however they're typed: Montréal or Montreal, St. or St."""
    text = unicodedata.normalize("NFKD", team).encode("ascii", "ignore").decode()
    return text.replace(".", "")


def badge(team, color, fighter=False):
    """A raised coin in the team's color. Our own design, not the team's logo."""
    red, green, blue = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    ink = "#14181b" if red * .299 + green * .587 + blue * .114 > 135 else "#ffffff"
    code = TEAM_CODES.get(plain(team))
    size = ""
    if not code:
        words = team.split()
        # Fighters get their initials. College and soccer teams get one letter.
        code = (words[0][0] + words[-1][0] if fighter and len(words) > 1 else team[:1]).upper()
        size = ";font-size:15px"
    return (f'<div class="ef-badge" aria-hidden="true" '
            f'style="background:{color};color:{ink}{size}">{safe(code)}</div>')


def team_colors(game):
    return (TEAM_COLORS.get(plain(game["away_team"]), AWAY_COLOR),
            TEAM_COLORS.get(plain(game["home_team"]), HOME_COLOR))


def side_badge(side, game, sport):
    """The badge for a bet, or nothing for Over, Under and Draw."""
    for team, color in zip((game["away_team"], game["home_team"]), team_colors(game)):
        if side == team:
            return badge(team, color, sport == "UFC")
    return ""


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


def field(game, bets, market_key, sport):
    """A tilted playing surface. Each side owns as much of it as its fair chance."""
    sides = list_sides(game, market_key, sport)
    fair = {b["side"]: b["fair"] for b in bets if b["fair"] is not None}
    if len(fair) == 1 and len(sides) == 2:
        known = next(iter(fair))
        fair[next(x for x in sides if x != known)] = 1 - fair[known]
    if len(fair) != len(sides):
        return ""
    if market_key == "totals":
        colors = [AWAY_COLOR, HOME_COLOR]
    else:
        colors = list(team_colors(game))
    if len(sides) == 3:
        colors.insert(1, DRAW_COLOR)
    shares = [fair[x] for x in sides]
    percents = [round(x * 100) for x in shares]
    if len(sides) == 2:
        percents[1] = 100 - percents[0]
    parts = "".join(f'<div style="width:{x:.1%};background:{c}"></div>' for x, c in zip(shares, colors))
    dark = parts.replace('"></div>', ';filter:brightness(.55)"></div>')
    marks, spot = "", 0
    for x in shares[:-1]:
        spot += x
        marks += f'<div class="ef-first" style="left:{spot:.1%}"></div>'
    places = ["", " ef-mid-col", " ef-r"] if len(sides) == 3 else ["", " ef-r"]
    numbers = "".join(
        f'<div class="{place.strip()}"><div class="ef-big ef-pct">{n}%</div>'
        + ('<div class="ef-dim">Draw</div>' if name == "Draw" else "") + "</div>"
        for name, n, place in zip(sides, percents, places))
    label = ", ".join(f"{name} {n}%" for name, n in zip(sides, percents))
    three = " ef-three" if len(sides) == 3 else ""
    return (
        f'<div class="ef-dim" style="margin-top:10px">{CHANCE_NAMES[market_key]}</div>'
        f'<div class="ef-teams{three}">{numbers}</div>'
        f'<div class="ef-stage" role="img" aria-label="{safe(label)}"><div class="ef-field">'
        f'<div class="ef-turf">{parts}</div>'
        f'<div class="ef-lines{FLOOR_LINES.get(sport, "")}"></div>{marks}'
        f'<div class="ef-front">{dark}</div></div></div>')


def bet_row(bet, game, market_key, sport):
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
    warning = warning_for(bet) if good else ""
    edge = edge_tag(bet, " edge") if good else ""
    if warning:
        better = f'<div><b>{warning}</b></div>' + better
    tone = " ef-warn" if warning else " ef-good" if good else ""
    return (
        f'<div class="ef-bet{tone}">'
        f'<div class="ef-row"><div class="ef-team">{side_badge(bet["side"], game, sport)}'
        f'<div class="ef-big">{bet_name(bet, market_key)}</div></div>'
        f'<div class="ef-big ef-price">{bet["price"]:+}</div></div>'
        f'<div class="ef-row"><div>{safe(bet["book"])}</div>{edge}</div>'
        f'<div class="ef-dim">{detail}</div>{better}</div>')


def show_game(game, bets, market_key, hurt_qbs, sport):
    when = f"{start_time(game).astimezone(MY_TIME):%a %b %d, %I:%M %p} Central"
    rows = "".join(bet_row(b, game, market_key, sport) for b in bets)
    draw('<div class="ef ef-game">'
         f'<div class="ef-dim">{when}</div>'
         f'<div class="ef-teams"><div class="ef-team">{side_badge(game["away_team"], game, sport)}'
         f'<div class="ef-big">{safe(game["away_team"])}</div></div>'
         f'<div class="ef-team ef-r"><div class="ef-big">{safe(game["home_team"])}</div>'
         f'{side_badge(game["home_team"], game, sport)}</div></div>'
         + field(game, bets, market_key, sport)
         + (rows or '<div class="ef-bet">No odds posted yet.</div>')
         + qb_box(game, hurt_qbs) + "</div>")


def edge_tag(bet, word=""):
    look = "ef-edge ef-check" if warning_for(bet) else "ef-edge"
    return f'<span class="{look}">{bet["edge"]:+.1%}{word}</span>'


def find_picks(rated, sport):
    """Every flagged price, as (bet, game, sport, whether a QB is hurt)."""
    return [(bet, game, sport, any(qbs.get(t) for t in (game["away_team"], game["home_team"])))
            for game, bets, qbs in rated for bet in bets if is_flagged(bet)]


def pick_order(pick):
    """Trustworthy edges first, then biggest first."""
    return bool(warning_for(pick[0])), -pick[0]["edge"]


def pick_row(pick, market_key, home=False):
    bet, game, sport, qb_news = pick
    note = ""
    if home or bet.get("stat") or bet["side"] in ("Over", "Under", "Draw"):
        word = "vs" if sport == "UFC" else "at"
        note = f'{safe(game["away_team"])} {word} {safe(game["home_team"])}<br>'
    if bet.get("stat"):
        note = safe(bet["stat"]) + ", " + note
    if home:
        note += f"{start_time(game).astimezone(MY_TIME):%a %b %d, %I:%M %p}, "
        mark = f'<div class="ef-icon" role="img" aria-label="{sport}">{ICONS[sport]}</div>'
    else:
        mark = side_badge(bet["side"], game, sport)
    warning = warning_for(bet)
    return (
        f'<div class="ef-pick"><div class="ef-team">{mark}'
        f'<div><div class="ef-big">{bet_name(bet, market_key)} '
        f'{bet["price"]:+}</div><div class="ef-dim">{note}{safe(bet["book"])}'
        f'{", QB on injury report" if qb_news else ""}'
        f'{"<br>" + warning if warning else ""}</div></div></div>{edge_tag(bet)}</div>')


def board(title, note, rows):
    draw('<div class="ef ef-board"><div class="ef-row" style="padding-bottom:10px">'
         f'<div class="ef-big" style="font-size:22px">{title}</div>'
         f'<div class="ef-dim">{note}</div></div>{rows}</div>')


def show_board(rated, market_key, sport):
    """The three best flagged prices for one league."""
    picks = sorted(find_picks(rated, sport), key=pick_order)
    rows = "".join(pick_row(p, market_key) for p in picks[:3])
    board("Best prices right now", f"{len(picks)} flagged" if picks else "",
          rows or '<div class="ef-pick">No good prices right now. Passing is fine.</div>')


# ---------- the home page ----------

@st.cache_resource
def last_scan():
    """The latest all-sports scan, kept so opening the page costs nothing."""
    return {}


def scan_all(api_key):
    """Moneylines for each sport's main league. Uses up to one request each."""
    found, missed, times, left = {}, [], [], None
    for sport, leagues in SPORTS.items():
        league, sport_key = next(iter(leagues.items()))
        try:
            games, left, fetched = get_games(sport_key, "h2h", api_key)
            found[sport] = games
            times.append(fetched)
        except urllib.error.HTTPError as error:
            if error.code == 401:
                st.error("Key refused. Check it's right and has requests left.")
                return
            missed.append(league)
        except OSError:
            missed.append(league)
    if not found:
        st.error("Couldn't reach the odds service. Try again in a minute.")
        return
    try:
        hurt_qbs = get_hurt_qbs()
    except Exception:  # never let the injury feed take the odds down
        hurt_qbs = {}
        missed.append("QB injury news")
    last_scan().update(found=found, missed=missed, time=min(times), left=left, qbs=hurt_qbs)


def show_home(api_key):
    if st.button("Scan all sports", key="scan"):
        with st.spinner("Checking every sport..."):
            scan_all(api_key)
    leagues = ", ".join(next(iter(x)) for x in SPORTS.values())
    st.caption(f"Checks moneylines for {leagues}. "
               f"Each scan uses up to {len(SPORTS)} of your free requests.")
    scan, now = last_scan(), datetime.now(timezone.utc)
    if not scan:
        board("Best edges, every sport", "", '<div class="ef-pick">Tap Scan all sports to start.</div>')
        return
    if now - scan["time"] > timedelta(hours=1):
        board("Best edges, every sport", "", '<div class="ef-pick">The last scan is over an hour '
              'old, so its prices may be gone. Tap Scan all sports.</div>')
        return
    picks = []
    for sport, games in scan["found"].items():
        rated = []
        for game in games:
            until = start_time(game) - now
            if until > timedelta(0):
                qbs = scan["qbs"] if sport == "Football" and until < timedelta(days=7) else {}
                rated.append((game, rate_game(game, "h2h", sport), qbs))
        picks += find_picks(rated, sport)
    picks.sort(key=pick_order)
    solid = [p for p in picks if not warning_for(p[0])]
    shaky = [p for p in picks if warning_for(p[0])]
    board("Best edges, every sport", f"{len(solid)} found",
          "".join(pick_row(p, "h2h", home=True) for p in solid[:10])
          or '<div class="ef-pick">No good prices right now. Passing is fine.</div>')
    if shaky:
        board("Double-check these", f"{len(shaky)} found",
              "".join(pick_row(p, "h2h", home=True) for p in shaky[:5]))
    if scan["missed"]:
        st.warning("Couldn't load: " + ", ".join(scan["missed"]) + ".")
    st.caption(
        f"Scanned {scan['time'].astimezone(MY_TIME):%I:%M %p} Central. "
        f"API requests left: {scan['left'] or 'unknown'}. "
        "Green means the price beats the sharp book's fair number, not that the bet will win. "
        "Yellow means check it first. Look at the live price and the injury news before betting.")


# ---------- player props ----------

def short_name(game):
    codes = [TEAM_CODES.get(plain(t), t) for t in (game["away_team"], game["home_team"])]
    return f"{codes[0]} at {codes[1]}"


def prop_picks(entries):
    """Every flagged prop in these saved (stat key, entry) pairs."""
    try:
        hurt_qbs = get_hurt_qbs()
    except Exception:  # never let the injury feed take the props down
        hurt_qbs = {}
    picks = []
    for stat_key, entry in entries:
        league, game = entry["league"], entry["event"]
        if start_time(game) <= datetime.now(timezone.utc):
            continue
        sport = next(name for name, x in SPORTS.items() if league in x)
        stat = next(name for name, key in PROPS[league].items() if key == stat_key)
        qb_news = league == "NFL" and any(
            hurt_qbs.get(t) for t in (game["away_team"], game["home_team"]))
        for player, offers in read_props(game, stat_key).items():
            for bet in rate_prop(offers):
                if is_flagged(bet):
                    named = {**bet, "side": f"{player} {bet['side'].lower()}", "stat": stat}
                    picks.append((named, game, sport, qb_news))
    return sorted(picks, key=pick_order)


def show_top_props(leagues):
    """The best props from everything scanned in the last 30 minutes. Costs nothing."""
    entries = [(stat_key, entry) for (event_id, stat_key), entry in list(saved_props().items())
               if entry["league"] in leagues and fresh_props(event_id, stat_key)]
    if not entries:
        return False
    picks = prop_picks(entries)
    solid = [p for p in picks if not warning_for(p[0])]
    shaky = [p for p in picks if warning_for(p[0])]
    games = len({entry["event"]["id"] for _, entry in entries})
    board("Top player props", f"{len(solid)} found",
          "".join(pick_row(p, "totals", home=True) for p in solid[:10])
          or '<div class="ef-pick">No good prop prices right now. Passing is fine.</div>')
    if shaky:
        board("Props to double-check", f"{len(shaky)} found",
              "".join(pick_row(p, "totals", home=True) for p in shaky[:5]))
    oldest = min(entry["time"] for _, entry in entries)
    newest = max((entry for _, entry in entries), key=lambda e: e["time"])
    st.caption(f"From {games} {'game' if games == 1 else 'games'} scanned since "
               f"{oldest.astimezone(MY_TIME):%I:%M %p} Central. "
               f"API requests left: {newest['left'] or 'unknown'}. "
               "Make sure the player is playing, and check the live price, before betting.")
    return True


def requests_left():
    """The latest count we've seen, or None if we haven't seen one."""
    seen = [e for e in saved_props().values() if str(e["left"] or "").isdigit()]
    return int(max(seen, key=lambda e: e["time"])["left"]) if seen else None


def scan_props(league, todo, api_key):
    """Fetch props for several games, and say so if any couldn't load."""
    missed = 0
    for event_id, stat_keys in todo:
        try:
            load_props(league, event_id, stat_keys, api_key)
        except OSError as error:
            if getattr(error, "code", 0) in (401, 429):
                explain(error)
                return
            missed += 1
    if missed:
        st.warning(f"Couldn't load props for {missed} of {len(todo)} games.")


def show_prop_scan(league, coming, api_key):
    """One tap to check every stat in the next few games."""
    size = st.session_state.get(f"size {league}", "Next 2 games")
    draw(f"<style>{light_up('size', SCAN_SIZES, size)}</style>"
         '<div class="ef ef-big" style="font-size:24px">Find the top props</div>')
    choose("size", SCAN_SIZES, f"size {league}")
    todo = []
    for game in coming[:SCAN_SIZES[size]]:
        need = [key for key in PROPS[league].values() if not fresh_props(game["id"], key)]
        if need:
            todo.append((game["id"], need))
    cost, left = sum(len(need) for _, need in todo), requests_left()
    if not todo:
        st.caption("These games are already scanned. You can scan them again after 30 minutes.")
    elif left is not None and cost > left:
        st.warning(f"That scan could use {cost} requests and you have {left} left. Pick fewer games.")
    else:
        if st.button(f"Scan props (up to {cost} requests)", key="scanall"):
            with st.spinner("Checking every stat..."):
                scan_props(league, todo, api_key)
    show_top_props([league])


def show_props(sport, league, api_key):
    sport_key, now = SPORTS[sport][league], datetime.now(timezone.utc)
    try:
        schedule = get_schedule(sport_key, api_key)
    except OSError as error:
        explain(error)
        return
    coming = sorted((g for g in schedule if timedelta(0) < start_time(g) - now < timedelta(days=7)),
                    key=start_time)[:16]
    if not coming:
        st.info(f"No {league} games in the next week.")
        return
    games = {short_name(g): g for g in reversed(coming)}
    names = [n for n in dict.fromkeys(short_name(g) for g in coming)]
    stats = PROPS[league]
    picked = st.session_state.get(f"game {league}")
    picked = picked if picked in games else names[0]
    stat = st.session_state.get(f"stat {league}", next(iter(stats)))
    game, stat_key = games[picked], stats[stat]
    show_prop_scan(league, coming, api_key)
    draw('<div class="ef ef-big" style="font-size:24px">Or look up one game</div>')
    draw(f"<style>{light_up('game', names, picked)}{light_up('stat', stats, stat)}</style>"
         f'<div class="ef ef-dim">Pick a game</div>')
    choose("game", names, f"game {league}")
    draw('<div class="ef ef-dim">Pick a stat</div>')
    choose("stat", stats, f"stat {league}")

    when = f"{start_time(game).astimezone(MY_TIME):%a %b %d, %I:%M %p} Central"
    have = fresh_props(game["id"], stat_key)
    if not have:
        if st.button(f"Get {stat.lower()} for {picked}", key="scan"):
            try:
                with st.spinner("Getting props..."):
                    load_props(league, game["id"], [stat_key], api_key)
                have = saved_props()[game["id"], stat_key]
            except OSError as error:
                if getattr(error, "code", 0) in (404, 422):
                    st.info("No props for that one right now.")
                else:
                    explain(error)
                return
    if not have:
        st.caption(f"{when}. This uses 1 of your free requests. Looking again within "
                   "30 minutes is free, and so is switching games before you tap.")
        return

    players = {name: rate_prop(offers) for name, offers in read_props(have["event"], stat_key).items()}
    players = {name: bets for name, bets in players.items() if bets}
    if not players:
        st.info(f"No books have {stat.lower()} up for this game yet. Try closer to game time.")
        return
    picks = prop_picks([(stat_key, have)])
    board(f"Best {stat.lower()} props", f"{len(picks)} flagged" if picks else "",
          "".join(pick_row(p, "totals") for p in picks[:5])
          or '<div class="ef-pick">No good prices right now. Passing is fine.</div>')
    order = sorted(players, key=lambda n: (not any(is_flagged(b) for b in players[n]), n))
    for name in order:
        rows = "".join(bet_row(b, game, "totals", sport) for b in players[name])
        draw(f'<div class="ef ef-game"><div class="ef-big" style="font-size:22px">{safe(name)}</div>'
             f'<div class="ef-dim">{safe(stat)}, {safe(picked)}, {when}</div>{rows}</div>')
    st.caption(
        f"Props from {have['time'].astimezone(MY_TIME):%I:%M %p} Central. "
        f"API requests left: {have['left'] or 'unknown'}. "
        "Green means the price beats the fair number by 3% or more, not that the bet will win. "
        "When Pinnacle has no price, fair is the average of the other books, which is a weaker test. "
        "Make sure the player is playing, and check the live price, before betting.")


def main():
    st.set_page_config(page_title="Edge finder", page_icon="🎯")
    pages = list(ICONS)
    sport = st.session_state.get("sport", "Home")
    glow = light_up("nav", pages, sport)
    if sport != "Home":
        leagues = SPORTS[sport]
        league = st.session_state.get(f"league {sport}", next(iter(leagues)))
        # UFC has no spreads.
        choices = [name for name in BETS if not (sport == "UFC" and name == "Spread")]
        if league in PROPS:
            choices.append("Player props")
        bet_type = st.session_state.get(f"bet {sport}", "Moneyline")
        if bet_type not in choices:
            bet_type = "Moneyline"
        glow += light_up("league", leagues, league) + light_up("bet", choices, bet_type)
    draw(STYLE.replace("</style>", glow + "</style>"))
    draw(header(sport))

    try:
        api_key = str(st.secrets["ODDS_API_KEY"]).strip()
    except (KeyError, FileNotFoundError):
        st.error("No API key yet. Add ODDS_API_KEY in this app's Secrets.")
        return

    choose("nav", pages, "sport")
    if sport == "Home":
        show_home(api_key)
        if not show_top_props(list(PROPS)):
            board("Top player props", "", '<div class="ef-pick">Open Football or Basketball, tap '
                  'Player props, and scan. The best ones will show here too.</div>')
        return
    if len(leagues) > 1:
        choose("league", leagues, f"league {sport}")
    choose("bet", choices, f"bet {sport}")
    if bet_type == "Player props":
        show_props(sport, league, api_key)
        return
    market_key = BETS[bet_type]
    only_edges = st.toggle("Only show flagged games")

    try:
        games, left, fetched = get_games(leagues[league], market_key, api_key)
    except urllib.error.HTTPError as error:
        if error.code in (404, 422):
            st.info(f"No {league} {'fights' if sport == 'UFC' else 'games'} with odds right now.")
        elif error.code == 401:
            st.error("Key refused. Check it's right and has requests left.")
        else:
            st.error(f"The odds service returned error {error.code}. Try again later.")
        return
    except OSError:
        st.error("Couldn't reach the odds service. Try again in a minute.")
        return

    hurt_qbs = {}
    injury_note = "Injury news only covers NFL quarterbacks, so check injuries yourself. "
    if league == "NFL":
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
        rated.append((game, rate_game(game, market_key, sport), hurt_qbs if this_week else {}))
    if rated:
        show_board(rated, market_key, sport)
    for game, bets, qbs in rated:
        if only_edges and not any(is_flagged(b) for b in bets):
            continue
        show_game(game, bets, market_key, qbs, sport)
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
