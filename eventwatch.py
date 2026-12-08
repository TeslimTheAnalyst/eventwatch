import hashlib
import json
import os
import random
import re
import sqlite3
import threading
import time
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import streamlit as st
from curl_cffi import requests

DB_PATH = Path("monitor_v1.db")
SPOTHERO_URL = "https://api.spothero.com/v2/search/transient"

USER_NAME = "Abdullahi Teslim"
USER_ROLE = "Supervisor & Ops"
DISPLAY_TZ = "Africa/Lagos"   # team works in Lagos; all times on screen use this
AUTO_REFRESH_SECONDS = 30     # page checks for new data this often and refreshes itself
BLOCK_CODES = {403, 429}      # SpotHero "blocked" / "too many requests"
GEOCODER_URL = "https://nominatim.openstreetmap.org/search"   # free OpenStreetMap venue lookup

COMMON_TIMEZONES = [
    "America/Los_Angeles",
    "America/Denver",
    "America/Chicago",
    "America/New_York",
    "America/Phoenix",
    "America/Detroit",
    "America/Toronto",
    "America/Vancouver",
    "America/Anchorage",
    "Pacific/Honolulu",
    "UTC",
]

VENUE_TZ_HINTS: List[Tuple[List[str], str]] = [
    (
        [
            "climate pledge", "seattle", "t-mobile park", "lumen field",
            "tacoma", "portland", "moda center", "crypto.com", "dodger",
            "sofi", "intuit dome", "chase center", "san francisco", "oakland",
            "wa", "or", "ca",
        ],
        "America/Los_Angeles",
    ),
    (
        [
            "denver", "ball arena", "coors field", "empower field",
            "salt lake", "delta center", "co", "ut",
        ],
        "America/Denver",
    ),
    (
        [
            "phoenix", "footprint center", "state farm stadium", "glendale",
            "tempe", "az",
        ],
        "America/Phoenix",
    ),
    (
        [
            "chicago", "united center", "wrigley", "guaranteed rate",
            "soldier field", "dallas", "att stadium", "american airlines center",
            "houston", "minute maid", "toyota center", "nashville", "bridgestone",
            "austin", "minneapolis", "target center", "us bank stadium",
            "st. louis", "milwaukee", "fiserv", "new orleans",
            "smoothie king", "superdome",
            "il", "tx", "tn", "mn", "mo", "wi",
        ],
        "America/Chicago",
    ),
    (
        [
            "little caesars", "detroit", "new york", "madison square", "msg",
            "barclays", "yankee", "citi field", "metlife", "boston", "td garden",
            "fenway", "gillette", "philadelphia", "citizens bank", "wells fargo",
            "lincoln financial", "atlanta", "state farm arena", "mercedes-benz stadium",
            "miami", "kaseya", "hard rock", "ford field",
            "cleveland", "rocket mortgage", "orlando", "kia center",
            "washington", "capital one", "charlotte", "spectrum center",
            "ny", "nj", "ma", "pa", "ga", "fl", "mi", "oh", "nc", "dc",
        ],
        "America/New_York",
    ),
]

VENUE_PRESETS: Dict[str, Tuple[float, float, str]] = {
    "climate pledge arena": (47.622100, -122.354000, "America/Los_Angeles"),
    "little caesars arena": (42.341100, -83.055300, "America/New_York"),
    "united center": (41.880690, -87.674176, "America/Chicago"),
    "madison square garden": (40.750504, -73.993439, "America/New_York"),
    "td garden": (42.366198, -71.062146, "America/New_York"),
    "crypto.com arena": (34.043018, -118.267254, "America/Los_Angeles"),
    "ball arena": (39.748660, -105.007710, "America/Denver"),
    "american airlines center": (32.790506, -96.810355, "America/Chicago"),
    "state farm arena": (33.757290, -84.396324, "America/New_York"),
    "kaseya center": (25.781401, -80.186969, "America/New_York"),
}

# ---------------------------------------------------------------------------
# Team venue list (from the EVENT VENUE column, 8 Dec 2026)
# name shown in the app  |  what to search on the map  |  venue time zone
# ---------------------------------------------------------------------------
ET, CT, MT, AZ, PT = "America/New_York", "America/Chicago", "America/Denver", "America/Phoenix", "America/Los_Angeles"
DET, TOR, EDM, VAN, HNL = "America/Detroit", "America/Toronto", "America/Edmonton", "America/Vancouver", "Pacific/Honolulu"

TEAM_VENUES: List[Tuple[str, str, str]] = [
    # ---- Chicago area ----
    ("United Center", "United Center, Chicago, IL", CT),
    ("Soldier Field", "Soldier Field, Chicago, IL", CT),
    ("Wrigley Field", "Wrigley Field, Chicago, IL", CT),
    ("Rate Field", "Rate Field, Chicago, IL", CT),
    ("Allstate Arena", "Allstate Arena, Rosemont, IL", CT),
    ("Huntington Bank Pavilion at Northerly Island", "Huntington Bank Pavilion, Northerly Island, Chicago, IL", CT),
    ("Copernicus Center", "Copernicus Center, Chicago, IL", CT),
    # ---- Midwest ----
    ("Progressive Field", "Progressive Field, Cleveland, OH", ET),
    ("Huntington Bank Field", "Huntington Bank Field, Cleveland, OH", ET),
    ("Ohio Stadium", "Ohio Stadium, Columbus, OH", ET),
    ("Value City Arena - Schottenstein Center", "Schottenstein Center, Columbus, OH", ET),
    ("Huntington Center", "Huntington Center, Toledo, OH", ET),
    ("Lindner Family Tennis Center", "Lindner Family Tennis Center, Mason, OH", ET),
    ("Comerica Park", "Comerica Park, Detroit, MI", DET),
    ("Little Caesars Arena", "Little Caesars Arena, Detroit, MI", DET),
    ("Michigan Stadium", "Michigan Stadium, Ann Arbor, MI", DET),
    ("Lucas Oil Stadium", "Lucas Oil Stadium, Indianapolis, IN", "America/Indiana/Indianapolis"),
    ("Everwise Amphitheater at White River State Park", "White River State Park amphitheater, Indianapolis, IN", "America/Indiana/Indianapolis"),
    ("American Family Field", "American Family Field, Milwaukee, WI", CT),
    ("American Family Insurance Amphitheater - Summerfest Grounds", "American Family Insurance Amphitheater, Milwaukee, WI", CT),
    ("Lambeau Field", "Lambeau Field, Green Bay, WI", CT),
    ("Resch Center", "Resch Center, Ashwaubenon, WI", CT),
    ("US Bank Stadium", "U.S. Bank Stadium, Minneapolis, MN", CT),
    ("Target Field", "Target Field, Minneapolis, MN", CT),
    ("The Armory", "The Armory, Minneapolis, MN", CT),
    ("Busch Stadium", "Busch Stadium, St. Louis, MO", CT),
    ("The Dome at America's Center", "The Dome at America's Center, St. Louis, MO", CT),
    ("T-Mobile Center", "T-Mobile Center, Kansas City, MO", CT),
    ("GEHA Field at Arrowhead Stadium", "Arrowhead Stadium, Kansas City, MO", CT),
    ("Music Hall at Kansas City Convention Center", "Music Hall, Kansas City Convention Center, Kansas City, MO", CT),
    ("Intrust Bank Arena", "Intrust Bank Arena, Wichita, KS", CT),
    # ---- Northeast ----
    ("MetLife Stadium", "MetLife Stadium, East Rutherford, NJ", ET),
    ("Prudential Center", "Prudential Center, Newark, NJ", ET),
    ("Yankee Stadium", "Yankee Stadium, Bronx, NY", ET),
    ("Citi Field", "Citi Field, Queens, NY", ET),
    ("Palace Theatre Albany", "Palace Theatre, Albany, NY", ET),
    ("Gillette Stadium", "Gillette Stadium, Foxborough, MA", ET),
    ("Agganis Arena", "Agganis Arena, Boston, MA", ET),
    ("SNHU Arena", "SNHU Arena, Manchester, NH", ET),
    ("Mohegan Sun Arena", "Mohegan Sun Arena, Uncasville, CT", ET),
    ("XL Center", "XL Center, Hartford, CT", ET),
    ("Xfinity Theatre", "Xfinity Theatre, Hartford, CT", ET),
    ("Lincoln Financial Field", "Lincoln Financial Field, Philadelphia, PA", ET),
    ("Xfinity Mobile Arena", "Xfinity Mobile Arena, Philadelphia, PA", ET),
    ("Freedom Mortgage Pavilion", "Freedom Mortgage Pavilion, Camden, NJ", ET),
    ("Acrisure Stadium", "Acrisure Stadium, Pittsburgh, PA", ET),
    ("PPG Paints Arena", "PPG Paints Arena, Pittsburgh, PA", ET),
    ("M&T Bank Stadium", "M&T Bank Stadium, Baltimore, MD", ET),
    ("Oriole Park at Camden Yards", "Oriole Park at Camden Yards, Baltimore, MD", ET),
    ("Northwest Stadium", "Northwest Stadium, Landover, MD", ET),
    ("The Anthem DC", "The Anthem, Washington, DC", ET),
    # ---- South / Southeast ----
    ("Mercedes-Benz Stadium", "Mercedes-Benz Stadium, Atlanta, GA", ET),
    ("State Farm Arena", "State Farm Arena, Atlanta, GA", ET),
    ("Truist Park", "Truist Park, Atlanta, GA", ET),
    ("Bobby Dodd Stadium", "Bobby Dodd Stadium, Atlanta, GA", ET),
    ("Cellairis Amphitheatre at Lakewood", "Lakewood Amphitheatre, Atlanta, GA", ET),
    ("Gas South Arena", "Gas South Arena, Duluth, GA", ET),
    ("Sanford Stadium", "Sanford Stadium, Athens, GA", ET),
    ("Johnny Mercer Theatre at Savannah Civic Center", "Savannah Civic Center, Savannah, GA", ET),
    ("Hard Rock Stadium", "Hard Rock Stadium, Miami Gardens, FL", ET),
    ("Kaseya Center", "Kaseya Center, Miami, FL", ET),
    ("Tropicana Field", "Tropicana Field, St. Petersburg, FL", ET),
    ("MidFlorida Credit Union Amphitheatre", "MidFlorida Credit Union Amphitheatre, Tampa, FL", ET),
    ("Kia Center", "Kia Center, Orlando, FL", ET),
    ("The Plaza Live", "The Plaza Live, Orlando, FL", ET),
    ("Carter-Finley Stadium", "Carter-Finley Stadium, Raleigh, NC", ET),
    ("Lenovo Center", "Lenovo Center, Raleigh, NC", ET),
    ("Red Hat Amphitheater", "Red Hat Amphitheater, Raleigh, NC", ET),
    ("Skyla Credit Union Amphitheatre", "Skyla Credit Union Amphitheatre, Charlotte, NC", ET),
    ("Harrah's Cherokee Center - Asheville", "Harrah's Cherokee Center, Asheville, NC", ET),
    ("Colonial Life Arena", "Colonial Life Arena, Columbia, SC", ET),
    ("Hampton Coliseum", "Hampton Coliseum, Hampton, VA", ET),
    ("Nissan Stadium", "Nissan Stadium, Nashville, TN", CT),
    ("Thompson-Boling Arena", "Thompson-Boling Arena, Knoxville, TN", ET),
    ("Legacy Arena", "Legacy Arena, Birmingham, AL", CT),
    ("Caesars Superdome", "Caesars Superdome, New Orleans, LA", CT),
    ("Champions Square", "Champions Square, New Orleans, LA", CT),
    # ---- Texas / Oklahoma ----
    ("AT&T Stadium", "AT&T Stadium, Arlington, TX", CT),
    ("Globe Life Field", "Globe Life Field, Arlington, TX", CT),
    ("American Airlines Center", "American Airlines Center, Dallas, TX", CT),
    ("The Factory in Deep Ellum", "The Factory in Deep Ellum, Dallas, TX", CT),
    ("Ariat Arena", "Dickies Arena, Fort Worth, TX", CT),
    ("Billy Bob's Texas", "Billy Bob's Texas, Fort Worth, TX", CT),
    ("NRG Stadium", "NRG Stadium, Houston, TX", CT),
    ("The Cynthia Woods Mitchell Pavilion", "Cynthia Woods Mitchell Pavilion, The Woodlands, TX", CT),
    ("Alamodome", "Alamodome, San Antonio, TX", CT),
    ("Darrell K Royal - Texas Memorial Stadium", "Darrell K Royal Texas Memorial Stadium, Austin, TX", CT),
    ("McLane Stadium", "McLane Stadium, Waco, TX", CT),
    ("Paycom Center", "Paycom Center, Oklahoma City, OK", CT),
    ("BOK Center", "BOK Center, Tulsa, OK", CT),
    # ---- Mountain / Arizona ----
    ("Empower Field at Mile High", "Empower Field at Mile High, Denver, CO", MT),
    ("Coors Field", "Coors Field, Denver, CO", MT),
    ("Fiddlers Green Amphitheatre", "Fiddler's Green Amphitheatre, Greenwood Village, CO", MT),
    ("Folsom Field", "Folsom Field, Boulder, CO", MT),
    ("State Farm Stadium", "State Farm Stadium, Glendale, AZ", AZ),
    ("Desert Diamond Arena", "Desert Diamond Arena, Glendale, AZ", AZ),
    ("Chase Field", "Chase Field, Phoenix, AZ", AZ),
    ("Arizona Financial Theatre", "Arizona Financial Theatre, Phoenix, AZ", AZ),
    # ---- West coast / Nevada / Hawaii ----
    ("SoFi Stadium", "SoFi Stadium, Inglewood, CA", PT),
    ("Intuit Dome", "Intuit Dome, Inglewood, CA", PT),
    ("Crypto.com Arena", "Crypto.com Arena, Los Angeles, CA", PT),
    ("LA Memorial Coliseum", "Los Angeles Memorial Coliseum, Los Angeles, CA", PT),
    ("Hollywood Bowl", "Hollywood Bowl, Los Angeles, CA", PT),
    ("Shrine Auditorium Los Angeles", "Shrine Auditorium, Los Angeles, CA", PT),
    ("Orpheum Theatre Los Angeles", "Orpheum Theatre, 842 S Broadway, Los Angeles, CA", PT),
    ("Rose Bowl", "Rose Bowl Stadium, Pasadena, CA", PT),
    ("Honda Center", "Honda Center, Anaheim, CA", PT),
    ("Angel Stadium", "Angel Stadium, Anaheim, CA", PT),
    ("Acrisure Arena", "Acrisure Arena, Palm Desert, CA", PT),
    ("Snapdragon Stadium", "Snapdragon Stadium, San Diego, CA", PT),
    ("Petco Park", "Petco Park, San Diego, CA", PT),
    ("Pechanga Arena", "Pechanga Arena, San Diego, CA", PT),
    ("The Observatory North Park", "The Observatory North Park, San Diego, CA", PT),
    ("Oracle Park", "Oracle Park, San Francisco, CA", PT),
    ("Chase Center", "Chase Center, San Francisco, CA", PT),
    ("Oakland Arena", "Oakland Arena, Oakland, CA", PT),
    ("Oakland Coliseum", "Oakland Coliseum, Oakland, CA", PT),
    ("SAP Center", "SAP Center, San Jose, CA", PT),
    ("Levi's Stadium", "Levi's Stadium, Santa Clara, CA", PT),
    ("T-Mobile Arena", "T-Mobile Arena, Las Vegas, NV", PT),
    ("The Chelsea at The Cosmopolitan of Las Vegas", "The Cosmopolitan of Las Vegas, Las Vegas, NV", PT),
    ("Climate Pledge Arena", "Climate Pledge Arena, Seattle, WA", PT),
    ("T-Mobile Park", "T-Mobile Park, Seattle, WA", PT),
    ("WaMu Theater", "WaMu Theater, Seattle, WA", PT),
    ("Angel of the Winds Arena", "Angel of the Winds Arena, Everett, WA", PT),
    ("Neal S. Blaisdell Arena", "Neal S. Blaisdell Arena, Honolulu, HI", HNL),
    # ---- Canada ----
    ("Rogers Stadium", "Rogers Stadium, Toronto, ON", TOR),
    ("Danforth Music Hall", "Danforth Music Hall, Toronto, ON", TOR),
    ("Commonwealth Stadium", "Commonwealth Stadium, Edmonton, AB", EDM),
    ("Rogers Place", "Rogers Place, Edmonton, AB", EDM),
    ("BC Place Stadium", "BC Place, Vancouver, BC", VAN),
]

# Spellings the team actually types -> the venue name above (lower-case keys)
TEAM_VENUE_ALIASES: Dict[str, str] = {
    "all state arena": "Allstate Arena",
    "guaranteed rate field": "Rate Field",
    "wrigley fields": "Wrigley Field",
    "globe life": "Globe Life Field",
    "carter-finley": "Carter-Finley Stadium",
    "fiddler's green amphitheatre": "Fiddlers Green Amphitheatre",
    "dickies arena": "Ariat Arena",
    "theanthem washington": "The Anthem DC",
    "the anthem": "The Anthem DC",
    "value city arena - schottenstein": "Value City Arena - Schottenstein Center",
    "schottenstein center": "Value City Arena - Schottenstein Center",
    "geha field at arrowhead": "GEHA Field at Arrowhead Stadium",
    "arrowhead stadium": "GEHA Field at Arrowhead Stadium",
    "huntington bank field (former cleveland browns stadium": "Huntington Bank Field",
    "huntington bank field (former cleveland browns stadium)": "Huntington Bank Field",
    "midflorida credit union amphitheatre at the florida state fairgrounds": "MidFlorida Credit Union Amphitheatre",
    "music hall at kansas city convention center - complex": "Music Hall at Kansas City Convention Center",
    "the factory in deep ellum - complex": "The Factory in Deep Ellum",
    "the meadows music theatre": "Xfinity Theatre",
    "wells fargo center": "Xfinity Mobile Arena",
    "fedexfield": "Northwest Stadium",
    "pnc arena": "Lenovo Center",
    "u.s. bank stadium": "US Bank Stadium",
    "la memorial coliseum": "LA Memorial Coliseum",
    "los angeles memorial coliseum": "LA Memorial Coliseum",
    "rose bowl stadium": "Rose Bowl",
}


def _venue_key(text: str) -> str:
    t = (text or "").replace("’", "'").strip().strip('"').lower()
    t = re.sub(r"\s+\d{1,2}(:\d{2})?\s*(am|pm)\b.*$", "", t)          # "T-Mobile Park   5pm"
    t = re.sub(r"\s+(parking lots?|parking)$", "", t)                   # "Soldier Field Parking Lots"
    return re.sub(r"\s+", " ", t).strip()


_TEAM_BY_KEY = {_venue_key(n): (n, q, tz) for n, q, tz in TEAM_VENUES}


def find_team_venue(text: str) -> Optional[Tuple[str, str, str]]:
    """Match what someone typed to the team venue list (any capitals, common misspellings)."""
    k = _venue_key(text)
    if not k:
        return None
    if k in _TEAM_BY_KEY:
        return _TEAM_BY_KEY[k]
    alias = TEAM_VENUE_ALIASES.get(k)
    return _TEAM_BY_KEY.get(_venue_key(alias)) if alias else None


_POLL_LOCK = threading.Lock()


def window_problem(event_start_local: str, event_end_local: str) -> Optional[str]:
    """Return a plain message if the start/end pair is unusable, else None."""
    try:
        start_dt = datetime.strptime(event_start_local.strip(), "%Y-%m-%d %H:%M")
        end_dt = datetime.strptime(event_end_local.strip(), "%Y-%m-%d %H:%M")
    except Exception:
        return "Start/End must look like 2026-12-08 18:00"
    if end_dt <= start_dt:
        return (f"Event End ({event_end_local}) is not after Event Start ({event_start_local}). "
                "For events that finish after midnight, use the next day's date.")
    return None


def fmt_local(iso_utc: Optional[str], with_seconds: bool = False) -> str:
    """Show a stored UTC timestamp in Lagos time."""
    if not iso_utc:
        return "Never"
    try:
        dt = datetime.fromisoformat(str(iso_utc))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(ZoneInfo(DISPLAY_TZ)).strftime(
            "%Y-%m-%d %H:%M:%S" if with_seconds else "%Y-%m-%d %H:%M") + " Lagos"
    except Exception:
        return str(iso_utc)[:19]
_WORKER_STARTED = False


# ---------------------------------------------------------------------------
# Venue Preset & Timezone Auto-Detection
# ---------------------------------------------------------------------------
def match_venue_preset(venue_name: str) -> Optional[Tuple[float, float, str]]:
    cleaned = (venue_name or "").strip().lower()
    if not cleaned:
        return None
    for key, coords in VENUE_PRESETS.items():
        if key in cleaned:
            return coords
    return None


def detect_timezone_from_venue(
    venue_name: str,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    fallback: str = "America/Los_Angeles",
) -> str:
    text = f" {(venue_name or '').lower()} "
    for keywords, tz_name in VENUE_TZ_HINTS:
        for kw in keywords:
            if f" {kw} " in text or (len(kw) > 3 and kw in text):
                return tz_name

    if lat is not None and lon is not None and not (float(lat) == 0.0 and float(lon) == 0.0):
        try:
            from timezonefinder import TimezoneFinder  # type: ignore

            tf = TimezoneFinder()
            found = tf.timezone_at(lat=float(lat), lng=float(lon))
            if found:
                return found
        except Exception:
            pass

    return fallback


def tz_from_coords(lat: float, lon: float) -> Optional[str]:
    try:
        from timezonefinder import TimezoneFinder  # type: ignore
        return TimezoneFinder().timezone_at(lat=float(lat), lng=float(lon))
    except Exception:
        return None


def geocode_venue(venue_name: str) -> Optional[Tuple[float, float, str]]:
    """Look a venue up on OpenStreetMap (US & Canada). Results are cached in the database."""
    q = " ".join((venue_name or "").split()).lower()
    if len(q) < 3:
        return None
    with get_conn() as conn:
        hit = conn.execute("SELECT lat, lon, label FROM venue_geo WHERE query = ?", (q,)).fetchone()
    if hit:
        return float(hit["lat"]), float(hit["lon"]), str(hit["label"])
    try:
        resp = requests.get(
            GEOCODER_URL,
            params={"q": venue_name, "format": "jsonv2", "limit": 1, "countrycodes": "us,ca"},
            headers={"User-Agent": "EventWatch/1.0 (internal parking monitor)"},
            timeout=10,
        )
        results = resp.json() if resp.status_code == 200 else []
    except Exception:
        return None
    if not results:
        return None
    lat, lon, label = float(results[0]["lat"]), float(results[0]["lon"]), str(results[0].get("display_name", ""))
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO venue_geo (query, lat, lon, label, created_at_utc) VALUES (?, ?, ?, ?, ?)",
            (q, lat, lon, label, datetime.now(ZoneInfo("UTC")).isoformat()),
        )
        conn.commit()
    return lat, lon, label


def geo_is_cached(query: str) -> bool:
    q = " ".join((query or "").split()).lower()
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM venue_geo WHERE query = ?", (q,)).fetchone() is not None


def on_pick_venue() -> None:
    choice = st.session_state.get("pick_venue") or ""
    if choice:
        st.session_state["new_venue_name"] = choice
        on_venue_name_change()


def on_venue_name_change() -> None:
    venue_name = st.session_state.get("new_venue_name", "")
    st.session_state["preview_facilities"] = []
    st.session_state["geo_label"] = ""
    preset = match_venue_preset(venue_name)
    if preset:
        st.session_state["new_lat"] = float(preset[0])
        st.session_state["new_lon"] = float(preset[1])
        st.session_state["new_tz_select"] = preset[2]
        st.session_state["geo_label"] = "Saved venue"
        return
    team = find_team_venue(venue_name)
    if team:
        name, query, tz = team
        st.session_state["new_venue_name"] = name
        st.session_state["new_tz_select"] = tz
        geo = geocode_venue(query)
        if geo:
            st.session_state["new_lat"], st.session_state["new_lon"] = geo[0], geo[1]
            st.session_state["geo_label"] = geo[2]
        else:
            st.session_state["new_lat"] = st.session_state["new_lon"] = 0.0
            st.session_state["geo_label"] = "NOT FOUND"
        return
    geo = geocode_venue(venue_name)
    if geo:
        lat, lon, label = geo
        st.session_state["new_lat"] = lat
        st.session_state["new_lon"] = lon
        st.session_state["new_tz_select"] = tz_from_coords(lat, lon) or detect_timezone_from_venue(venue_name)
        st.session_state["geo_label"] = label
    else:
        st.session_state["new_lat"] = 0.0
        st.session_state["new_lon"] = 0.0
        st.session_state["new_tz_select"] = detect_timezone_from_venue(venue_name, fallback="America/New_York")
        st.session_state["geo_label"] = "NOT FOUND"


# ---------------------------------------------------------------------------
# Database Layer (SQLite WAL)
# ---------------------------------------------------------------------------
def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS watch_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                venue_name TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                timezone TEXT NOT NULL,
                event_start_local TEXT NOT NULL,
                event_end_local TEXT NOT NULL,
                pre_buffer_mins INTEGER NOT NULL DEFAULT 90,
                post_buffer_mins INTEGER NOT NULL DEFAULT 60,
                interval_mins INTEGER NOT NULL DEFAULT 10,
                low_spot_threshold INTEGER NOT NULL DEFAULT 5,
                facility_mode TEXT NOT NULL DEFAULT 'all',
                selected_ids_json TEXT NOT NULL DEFAULT '[]',
                ignore_window INTEGER NOT NULL DEFAULT 1,
                active INTEGER NOT NULL DEFAULT 1,
                last_checked_utc TEXT,
                last_status TEXT NOT NULL DEFAULT 'Pending',
                last_hash TEXT,
                last_snapshot_json TEXT NOT NULL DEFAULT '[]',
                created_at_utc TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                venue_name TEXT NOT NULL,
                event_start_local TEXT NOT NULL,
                facility_name TEXT NOT NULL DEFAULT '',
                rate_usd REAL,
                spots_left INTEGER,
                threshold INTEGER NOT NULL DEFAULT 5,
                severity TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                acknowledged INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS venue_geo (
                query TEXT PRIMARY KEY, lat REAL NOT NULL, lon REAL NOT NULL,
                label TEXT NOT NULL DEFAULT '', created_at_utc TEXT NOT NULL
            )
            """
        )
        conn.commit()


def state_get(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def state_set(**values: Any) -> None:
    with get_conn() as conn:
        for k, v in values.items():
            conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (k, str(v)))
        conn.commit()


# ---------------------------------------------------------------------------
# SpotHero health & blocking protection (item 10 / setback 2)
# ---------------------------------------------------------------------------
def cooldown_until() -> Optional[datetime]:
    raw = state_get("cooldown_until_utc")
    if not raw:
        return None
    dt = datetime.fromisoformat(raw)
    return dt if dt > datetime.now(ZoneInfo("UTC")) else None


def record_source_result(ok: bool, status_msg: str = "") -> None:
    """Remember whether SpotHero answered. On 403/429, pause ALL checks and wait longer each time."""
    now = datetime.now(ZoneInfo("UTC"))
    if ok:
        state_set(fail_streak=0, block_strikes=0, last_ok_utc=now.isoformat())
        return
    streak = int(state_get("fail_streak", "0") or 0) + 1
    values: Dict[str, Any] = {"fail_streak": streak, "last_error": status_msg[:200]}
    if streak == 1:
        values["first_fail_utc"] = now.isoformat()
    code = None
    if status_msg.startswith("HTTP "):
        try:
            code = int(status_msg[5:8])
        except ValueError:
            pass
    if code in BLOCK_CODES:
        strikes = int(state_get("block_strikes", "0") or 0) + 1
        wait = min(15 * 2 ** (strikes - 1), 240)          # 15, 30, 60, 120, 240 min
        values["block_strikes"] = strikes
        values["cooldown_until_utc"] = (now + timedelta(minutes=wait)).isoformat()
    state_set(**values)


def event_is_over(row: sqlite3.Row, now_utc: datetime) -> bool:
    try:
        tz = ZoneInfo(row["timezone"])
        end_dt = datetime.strptime(row["event_end_local"], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    except Exception:
        return False
    return now_utc > end_dt + timedelta(minutes=int(row["post_buffer_mins"]))


# ---------------------------------------------------------------------------
# SpotHero Fetch & Normalization
# ---------------------------------------------------------------------------
def build_spothero_params(
    lat: float,
    lon: float,
    tz_name: str,
    event_start_local: str,
    event_end_local: str,
) -> Dict[str, Any]:
    tz = ZoneInfo(tz_name)
    start_dt = datetime.strptime(event_start_local, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    end_dt = datetime.strptime(event_end_local, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    return {
        "lat": lat,
        "lon": lon,
        "starts": (start_dt - timedelta(minutes=30)).isoformat(),
        "ends": (end_dt + timedelta(minutes=30)).isoformat(),
        "include_sold_out": "true",
    }


def fetch_raw_facilities(
    lat: float,
    lon: float,
    tz_name: str,
    event_start_local: str,
    event_end_local: str,
) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    problem = window_problem(event_start_local, event_end_local)
    if problem:
        return None, f"Not sent: {problem} Fix the times below and click Save Times."
    params = build_spothero_params(lat, lon, tz_name, event_start_local, event_end_local)
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://spothero.com/",
        "Origin": "https://spothero.com",
    }
    try:
        resp = requests.get(
            SPOTHERO_URL,
            params=params,
            headers=headers,
            impersonate="chrome",
            timeout=20,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}"

        payload = resp.json()
        raw_items = (
            payload.get("facilities")
            or payload.get("results")
            or payload.get("data")
            or []
        )
        if not isinstance(raw_items, list):
            return None, "Unexpected payload structure"

        normalized: List[Dict[str, Any]] = []
        for item in raw_items:
            facility = item.get("facility") or {}
            common = facility.get("common") or {}
            availability = item.get("availability") or {}
            rates = item.get("rates") or []
            distance_obj = item.get("distance") or {}

            quote = (rates[0].get("quote") or {}) if rates else {}
            subtotal_cents = (
                (quote.get("advertised_price") or {}).get("value")
                or (quote.get("total_price") or {}).get("value")
            )
            subtotal_usd = round(subtotal_cents / 100, 2) if subtotal_cents is not None else None

            meters = distance_obj.get("linear_meters")
            dist_mi = round(meters / 1609.344, 2) if isinstance(meters, (int, float)) else None

            normalized.append(
                {
                    "id": str(common.get("id") or ""),
                    "name": common.get("title") or "Unknown Facility",
                    "rate_usd": subtotal_usd,
                    "available_spaces": availability.get("available_spaces"),
                    "available": bool(availability.get("available", False)),
                    "distance_mi": dist_mi,
                }
            )
        return normalized, "OK"
    except Exception as exc:
        return None, f"Request error: {exc}"


def filter_facilities(
    all_items: List[Dict[str, Any]],
    facility_mode: str,
    selected_ids: List[str],
    top_n: int = 15,
) -> List[Dict[str, Any]]:
    if facility_mode == "selected":
        wanted = {str(x) for x in selected_ids}
        return [item for item in all_items if str(item.get("id")) in wanted]
    return all_items[:top_n]


def is_within_window(row: sqlite3.Row, now_utc: datetime) -> bool:
    if int(row["ignore_window"]) == 1:
        return True
    tz = ZoneInfo(row["timezone"])
    now_local = now_utc.astimezone(tz)
    start_dt = datetime.strptime(row["event_start_local"], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    end_dt = datetime.strptime(row["event_end_local"], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    return (start_dt - timedelta(minutes=int(row["pre_buffer_mins"]))) <= now_local <= (
        end_dt + timedelta(minutes=int(row["post_buffer_mins"]))
    )


def is_due(row: sqlite3.Row, now_utc: datetime) -> bool:
    last_str = row["last_checked_utc"]
    if not last_str:
        return True
    last_dt = datetime.fromisoformat(last_str)
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=ZoneInfo("UTC"))
    return ((now_utc - last_dt).total_seconds() / 60.0) >= float(row["interval_mins"])


def compute_hash(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Change & Low-Spot Alarm Evaluation
# ---------------------------------------------------------------------------
def evaluate_changes(
    threshold: int,
    prev_list: List[Dict[str, Any]],
    curr_list: List[Dict[str, Any]],
    is_first_snapshot: bool,
) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    prev_by_id = {str(x["id"]): x for x in prev_list if x.get("id")}
    curr_by_id = {str(x["id"]): x for x in curr_list if x.get("id")}

    if is_first_snapshot:
        for item in curr_list:
            spots = item.get("available_spaces")
            avail = item.get("available")
            name = item.get("name") or "Unknown"
            price = item.get("rate_usd")
            if isinstance(spots, int) and 0 < spots <= threshold and avail:
                alerts.append(
                    {
                        "facility_name": name,
                        "rate_usd": price,
                        "spots_left": spots,
                        "threshold": threshold,
                        "severity": "LOW_SPOTS",
                        "message": f"{name} — {spots} spot(s) left (Price: ${price} | Threshold: <= {threshold} spots)",
                    }
                )
            elif avail is False or spots == 0:
                alerts.append(
                    {
                        "facility_name": name,
                        "rate_usd": price,
                        "spots_left": 0,
                        "threshold": threshold,
                        "severity": "SOLD_OUT",
                        "message": f"{name} — SOLD OUT (Price: ${price})",
                    }
                )
        return alerts

    for fid, curr in curr_by_id.items():
        prev = prev_by_id.get(fid)
        name = curr.get("name") or "Unknown"
        c_spots = curr.get("available_spaces")
        c_price = curr.get("rate_usd")
        c_avail = bool(curr.get("available"))

        if not prev:
            alerts.append(
                {
                    "facility_name": name,
                    "rate_usd": c_price,
                    "spots_left": c_spots,
                    "threshold": threshold,
                    "severity": "INFO",
                    "message": f"New listing tracked: {name} — ${c_price}, {c_spots} spot(s) left.",
                }
            )
            continue

        p_spots = prev.get("available_spaces")
        p_price = prev.get("rate_usd")
        p_avail = bool(prev.get("available"))

        if p_avail and (not c_avail or c_spots == 0):
            alerts.append(
                {
                    "facility_name": name,
                    "rate_usd": c_price,
                    "spots_left": 0,
                    "threshold": threshold,
                    "severity": "SOLD_OUT",
                    "message": f"{name} — SOLD OUT (was {p_spots} spot(s) at ${p_price})",
                }
            )
        elif (not p_avail or p_spots == 0) and c_avail and (c_spots is None or c_spots > 0):
            alerts.append(
                {
                    "facility_name": name,
                    "rate_usd": c_price,
                    "spots_left": c_spots,
                    "threshold": threshold,
                    "severity": "REOPENED",
                    "message": f"{name} — Reopened with {c_spots} spot(s) at ${c_price}",
                }
            )
        elif isinstance(c_spots, int) and c_avail:
            crossed_into_low = (
                (p_spots is None or not isinstance(p_spots, int) or p_spots > threshold)
                and 0 < c_spots <= threshold
            )
            dropped_further_when_low = (
                isinstance(p_spots, int) and 0 < c_spots < p_spots and c_spots <= threshold
            )
            if crossed_into_low or dropped_further_when_low:
                alerts.append(
                    {
                        "facility_name": name,
                        "rate_usd": c_price,
                        "spots_left": c_spots,
                        "threshold": threshold,
                        "severity": "LOW_SPOTS",
                        "message": f"{name} — {c_spots} spot(s) left (was {p_spots} | Price: ${c_price} | Threshold: <= {threshold} spots)",
                    }
                )

        if p_price is not None and c_price is not None and c_price != p_price:
            direction = "dropped" if c_price < p_price else "jumped"
            alerts.append(
                {
                    "facility_name": name,
                    "rate_usd": c_price,
                    "spots_left": c_spots,
                    "threshold": threshold,
                    "severity": "PRICE_CHANGE",
                    "message": f"{name} — Price {direction} (${p_price:.2f} -> ${c_price:.2f}, {c_spots} spot(s) left)",
                }
            )

    return alerts


def optional_external_hooks(venue_name: str, event_start: str, new_alerts: List[Dict[str, Any]]) -> None:
    if not new_alerts:
        return
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN")
    tg_chat = os.getenv("TELEGRAM_CHAT_ID")
    if tg_token and tg_chat:
        lines = [f"*{venue_name}* ({event_start})"] + [
            f"• [{a['severity']}] {a['message']}" for a in new_alerts
        ]
        try:
            requests.post(
                f"https://api.telegram.org/bot{tg_token}/sendMessage",
                json={"chat_id": tg_chat, "text": "\n".join(lines), "parse_mode": "Markdown"},
                timeout=10,
            )
        except Exception:
            pass


def poll_due_jobs(force_all: bool = False) -> int:
    if not _POLL_LOCK.acquire(blocking=False):
        return 0
    polled_count = 0
    try:
        if cooldown_until():          # SpotHero blocked us recently: send nothing until the pause ends
            return 0
        now_utc = datetime.now(ZoneInfo("UTC"))
        now_iso = now_utc.isoformat()
        with get_conn() as conn:
            rows = conn.execute("SELECT * FROM watch_jobs WHERE active = 1 ORDER BY id ASC").fetchall()

        for row in rows:
            if event_is_over(row, now_utc):   # item 3: stop jobs once the event has finished
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE watch_jobs SET active = 0, last_status = ? WHERE id = ?",
                        ("Finished: event over, stopped automatically", row["id"]),
                    )
                    conn.commit()
                continue
            if not force_all:
                if not is_within_window(row, now_utc):
                    with get_conn() as conn:
                        conn.execute(
                            "UPDATE watch_jobs SET last_checked_utc = ?, last_status = ? WHERE id = ?",
                            (now_iso, "Outside Window", row["id"]),
                        )
                        conn.commit()
                    continue
                if not is_due(row, now_utc):
                    continue

            raw_all, status_msg = fetch_raw_facilities(
                lat=float(row["lat"]),
                lon=float(row["lon"]),
                tz_name=str(row["timezone"]),
                event_start_local=str(row["event_start_local"]),
                event_end_local=str(row["event_end_local"]),
            )
            if raw_all is None:
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE watch_jobs SET last_checked_utc = ?, last_status = ? WHERE id = ?",
                        (now_iso, f"Error: {status_msg}", row["id"]),
                    )
                    conn.commit()
                if not status_msg.startswith("Not sent"):
                    record_source_result(False, status_msg)
                    if cooldown_until():
                        break         # blocked: stop this round immediately
                time.sleep(random.uniform(1.5, 3.0))
                continue
            record_source_result(True)

            selected_ids = json.loads(row["selected_ids_json"] or "[]")
            watched_items = filter_facilities(
                raw_all,
                facility_mode=str(row["facility_mode"]),
                selected_ids=selected_ids,
                top_n=15,
            )
            new_hash = compute_hash(watched_items)
            prev_hash = row["last_hash"]
            prev_list = json.loads(row["last_snapshot_json"] or "[]")
            is_first = prev_hash is None

            if prev_hash != new_hash:
                new_alerts = evaluate_changes(
                    threshold=int(row["low_spot_threshold"]),
                    prev_list=prev_list,
                    curr_list=watched_items,
                    is_first_snapshot=is_first,
                )
                with get_conn() as conn:
                    for a in new_alerts:
                        conn.execute(
                            """
                            INSERT INTO alerts (
                                job_id, venue_name, event_start_local, facility_name,
                                rate_usd, spots_left, threshold, severity, message, created_at_utc, acknowledged
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                            """,
                            (
                                int(row["id"]),
                                str(row["venue_name"]),
                                str(row["event_start_local"]),
                                a.get("facility_name") or "",
                                a.get("rate_usd"),
                                a.get("spots_left"),
                                int(a.get("threshold") or row["low_spot_threshold"]),
                                a["severity"],
                                a["message"],
                                now_iso,
                            ),
                        )
                    conn.execute(
                        """
                        UPDATE watch_jobs
                        SET last_checked_utc = ?, last_status = ?, last_hash = ?, last_snapshot_json = ?
                        WHERE id = ?
                        """,
                        (now_iso, f"OK ({len(watched_items)} watched)", new_hash, json.dumps(watched_items), int(row["id"])),
                    )
                    conn.commit()
                optional_external_hooks(str(row["venue_name"]), str(row["event_start_local"]), new_alerts)
            else:
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE watch_jobs SET last_checked_utc = ?, last_status = ? WHERE id = ?",
                        (now_iso, f"OK ({len(watched_items)} watched, no change)", int(row["id"])),
                    )
                    conn.commit()

            polled_count += 1
            time.sleep(random.uniform(2.0, 4.5))
    finally:
        _POLL_LOCK.release()
    return polled_count


def _background_loop() -> None:
    while True:
        try:
            poll_due_jobs(force_all=False)
        except Exception:
            pass
        time.sleep(30)


def ensure_background_worker() -> None:
    global _WORKER_STARTED
    if not _WORKER_STARTED:
        _WORKER_STARTED = True
        threading.Thread(target=_background_loop, daemon=True).start()


def play_alarm_sound() -> None:
    st.components.v1.html(
        """
        <script>
        try {
            const ctx = new (window.AudioContext || window.webkitAudioContext)();
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = 'sine';
            osc.frequency.setValueAtTime(880, ctx.currentTime);
            gain.gain.setValueAtTime(0.15, ctx.currentTime);
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + 0.35);
        } catch (e) {}
        </script>
        """,
        height=0,
    )


# ---------------------------------------------------------------------------
# High-Contrast White Background + Deep Black Structures Styling
# ---------------------------------------------------------------------------
READABLE_BW_CSS = """
<style>
    .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"], [data-testid="stHeader"] {
        background-color: #ffffff !important;
        color: #000000 !important;
    }
    [data-testid="stMain"] h1,
    [data-testid="stMain"] h2,
    [data-testid="stMain"] h3,
    [data-testid="stMain"] h4,
    [data-testid="stMain"] label,
    [data-testid="stMain"] [data-testid="stWidgetLabel"],
    [data-testid="stMain"] [data-testid="stWidgetLabel"] p,
    [data-testid="stMain"] [data-testid="stRadio"] > label,
    [data-testid="stMain"] [data-testid="stRadio"] div[role="radiogroup"] label,
    [data-testid="stMain"] [data-testid="stRadio"] div[role="radiogroup"] label *,
    [data-testid="stMain"] [data-testid="stCheckbox"] label,
    [data-testid="stMain"] [data-testid="stCheckbox"] label *,
    [data-testid="stMain"] [data-testid="stCaptionContainer"],
    [data-testid="stMain"] [data-testid="stCaptionContainer"] * {
        color: #000000 !important;
        opacity: 1 !important;
    }

    [data-testid="stSidebar"] {
        background-color: #000000 !important;
        border-right: 2px solid #000000 !important;
    }
    [data-testid="stSidebar"] * {
        color: #ffffff !important;
        opacity: 1 !important;
    }

    .blk-box {
        background-color: #000000 !important;
        color: #ffffff !important;
        border: 1px solid #000000 !important;
        border-radius: 10px !important;
        padding: 16px 18px !important;
        margin-bottom: 14px !important;
    }
    .blk-box, .blk-box * {
        color: #ffffff !important;
        opacity: 1 !important;
    }
    .blk-sub {
        color: #e5e5e5 !important;
        font-size: 0.84rem !important;
    }
    .blk-big {
        color: #ffffff !important;
        font-size: 1.9rem !important;
        font-weight: 700 !important;
        line-height: 1.15 !important;
        margin: 4px 0 !important;
    }

    .stTextInput input,
    .stNumberInput input,
    .stSelectbox [data-baseweb="select"] > div,
    .stMultiSelect [data-baseweb="select"] > div {
        background-color: #000000 !important;
        color: #ffffff !important;
        border: 1px solid #000000 !important;
        border-radius: 8px !important;
    }
    .stTextInput input::placeholder {
        color: #d4d4d4 !important;
        opacity: 1 !important;
    }
    .stSelectbox span, .stSelectbox div, .stMultiSelect span, .stMultiSelect div {
        color: #ffffff !important;
    }

    .stButton > button {
        background-color: #000000 !important;
        color: #ffffff !important;
        border: 1px solid #000000 !important;
        border-radius: 8px !important;
        font-weight: 600 !important;
        opacity: 1 !important;
    }
    .stButton > button * {
        color: #ffffff !important;
    }
    .stButton > button:hover {
        background-color: #262626 !important;
        color: #ffffff !important;
    }

    [data-testid="stExpander"] {
        background-color: #000000 !important;
        border: 1px solid #000000 !important;
        border-radius: 10px !important;
        margin-bottom: 10px !important;
    }
    [data-testid="stExpander"] * {
        color: #ffffff !important;
        opacity: 1 !important;
    }
    /* ---- job card title bar: always black with white text ---- */
    [data-testid="stExpander"] details, [data-testid="stExpander"] summary,
    [data-testid="stExpander"] summary:hover, [data-testid="stExpander"] summary:focus {
        background-color: #000000 !important; color: #ffffff !important;
    }
    [data-testid="stExpander"] summary * { color: #ffffff !important; -webkit-text-fill-color: #ffffff !important; }

    /* ---- readable inputs, messages and buttons inside the black job cards ---- */
    [data-testid="stMain"] [data-testid="stExpander"] [data-testid="stWidgetLabel"],
    [data-testid="stMain"] [data-testid="stExpander"] [data-testid="stWidgetLabel"] p,
    [data-testid="stMain"] [data-testid="stExpander"] [data-testid="stCheckbox"] label,
    [data-testid="stMain"] [data-testid="stExpander"] [data-testid="stCheckbox"] label * {
        color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
    }
    [data-testid="stMain"] [data-testid="stExpander"] [data-baseweb="input"],
    [data-testid="stMain"] [data-testid="stExpander"] [data-baseweb="input"] *,
    [data-testid="stMain"] [data-testid="stExpander"] [data-baseweb="select"] > div,
    [data-testid="stMain"] [data-testid="stExpander"] [data-testid="stDateInputField"],
    [data-testid="stMain"] [data-testid="stExpander"] [data-testid="stTimeInputTimeDisplay"],
    [data-testid="stMain"] [data-testid="stExpander"] [data-baseweb="select"] > div * {
        background-color: #1f1f1f !important; color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
    }
    [data-testid="stExpander"] input,
    [data-testid="stExpander"] [data-baseweb="input"],
    [data-testid="stExpander"] [data-baseweb="base-input"],
    [data-testid="stExpander"] [data-baseweb="select"] > div {
        background-color: #1f1f1f !important; color: #ffffff !important;
        -webkit-text-fill-color: #ffffff !important; border-color: #555555 !important;
    }
    [data-testid="stExpander"] [data-testid="stAlert"] *,
    [data-testid="stExpander"] [data-testid="stAlertContainer"] * {
        color: #5c0a0a !important; -webkit-text-fill-color: #5c0a0a !important;
    }
    [data-testid="stExpander"] .stButton > button,
    [data-testid="stExpander"] .stFormSubmitButton > button,
    .stFormSubmitButton > button {
        background-color: #2b2b2b !important; color: #ffffff !important;
        border: 1px solid #6b6b6b !important; border-radius: 8px !important; font-weight: 600 !important;
    }
    [data-testid="stExpander"] .stButton > button:hover,
    .stFormSubmitButton > button:hover { background-color: #404040 !important; }

    /* ---- KPI cards: 4 across on desktop, 2x2 on phones ---- */
    .kpi-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 6px; }
    .kpi-grid .blk-box { margin-bottom: 0 !important; }
    [data-testid="stMetricValue"] > div { white-space: normal !important; }

    /* ---- top navigation: only shown on narrow screens (phones) ---- */
    .st-key-mobile_nav { display: none; }

    @media (max-width: 768px) {
        .st-key-mobile_nav {
            display: block; background: #ffffff; padding: 2px 0 6px; border-bottom: 2px solid #000000;
        }
        .st-key-mobile_nav div[role="radiogroup"] { flex-wrap: wrap; gap: 4px 14px; }
        [data-testid="stMainBlockContainer"], .block-container {
            padding: 4.2rem 0.7rem 3rem !important;   /* top space clears Streamlit's header bar */
        }
        .kpi-grid { grid-template-columns: repeat(2, 1fr); gap: 8px; }
        .blk-box { padding: 10px 12px !important; border-radius: 8px !important; }
        .blk-big { font-size: 1.35rem !important; }
        .blk-sub { font-size: 0.74rem !important; }
        [data-testid="stMain"] h2 { font-size: 1.35rem !important; }
        [data-testid="stMetricValue"] { font-size: 1.15rem !important; }
        [data-testid="stExpander"] summary p { white-space: normal !important; font-size: 0.9rem !important; }
        .stButton > button { min-height: 2.6rem; }
    }
</style>
"""


def date_time_pickers(prefix: str, start_d: date, start_t: dtime, end_t: dtime, next_day: bool) -> Tuple[str, str]:
    """Date + time pickers (venue local time). Returns 'YYYY-MM-DD HH:MM' strings."""
    p1, p2, p3, p4 = st.columns([1.2, 1, 1, 1.3])
    with p1:
        d = st.date_input("Event Date", value=start_d, key=f"{prefix}_date", format="YYYY-MM-DD")
    with p2:
        t_start = st.time_input("Starts (venue time)", value=start_t, key=f"{prefix}_tstart", step=300)
    with p3:
        t_end = st.time_input("Ends (venue time)", value=end_t, key=f"{prefix}_tend", step=300)
    with p4:
        st.write("")
        over_midnight = st.checkbox("Ends after midnight", value=next_day, key=f"{prefix}_nextday")
    end_d = d + timedelta(days=1) if over_midnight else d
    return f"{d:%Y-%m-%d} {t_start:%H:%M}", f"{end_d:%Y-%m-%d} {t_end:%H:%M}"


def render_add_venue_view() -> None:
    st.markdown(
        '<div class="blk-box"><h4>Add Venue & Event Watch Job</h4>'
        '<div class="blk-sub">Type a venue name and press Enter to auto-fill coordinates & timezone, or enter custom coordinates</div></div>',
        unsafe_allow_html=True,
    )

    if "new_lat" not in st.session_state:
        st.session_state["new_lat"] = 0.0
    if "new_lon" not in st.session_state:
        st.session_state["new_lon"] = 0.0
    if "new_tz_select" not in st.session_state:
        st.session_state["new_tz_select"] = COMMON_TIMEZONES[0]

    st.selectbox(
        f"Pick from the team venue list ({len(TEAM_VENUES)} venues)",
        [""] + sorted(n for n, _, _ in TEAM_VENUES),
        key="pick_venue",
        on_change=on_pick_venue,
        format_func=lambda x: x or "Choose a venue, or type a new one below",
    )
    venue_name = st.text_input(
        "Venue Name (press Enter after typing to auto-fill)",
        placeholder="e.g. Little Caesars Arena, United Center, Madison Square Garden",
        key="new_venue_name",
        on_change=on_venue_name_change,
    )

    geo_label = st.session_state.get("geo_label", "")
    if geo_label == "NOT FOUND":
        st.warning("Venue not found on the map. Check the spelling, add the city (e.g. 'Ball Arena Denver'), "
                   "or type the latitude and longitude.")
    elif geo_label and geo_label != "Saved venue":
        st.info(f"Found: {geo_label}. Check this is the right place before saving.")

    tz_options = list(COMMON_TIMEZONES)
    if st.session_state.get("new_tz_select") not in tz_options:
        tz_options.append(st.session_state["new_tz_select"])
    c1, c2, c3 = st.columns([1, 1, 1.4])
    with c1:
        lat = st.number_input("Latitude", format="%.6f", key="new_lat")
    with c2:
        lon = st.number_input("Longitude", format="%.6f", key="new_lon")
    with c3:
        tz_name = st.selectbox("Venue Timezone", tz_options, key="new_tz_select")

    event_start, event_end = date_time_pickers("new", date.today(), dtime(18, 0), dtime(23, 0), False)

    t3, t4 = st.columns(2)
    with t3:
        interval_mins = st.selectbox("Timer (Minutes)", [5, 10, 20], index=1, key="new_interval")
    with t4:
        low_spot_threshold = st.number_input(
            "Low-Spot Alert (<= X)", min_value=1, max_value=100, value=5, key="new_thresh"
        )

    m1, m2, m3 = st.columns([1.5, 1.5, 2])
    with m1:
        facility_mode_label = st.radio(
            "Facilities Mode",
            ["All Nearby (Top 15)", "Only Selected Facilities"],
            index=0,
            key="new_fac_mode",
        )
    with m2:
        ignore_window = st.checkbox("Start checking now (stops by itself after the event)", value=True, key="new_ignore_win")
    with m3:
        st.write("")
        if st.button("Preview Live Facilities", use_container_width=True):
            if float(lat) == 0.0 and float(lon) == 0.0:
                st.warning("Enter valid Latitude and Longitude first (or press Enter in Venue Name).")
            else:
                with st.spinner(f"Fetching facilities at ({lat:.4f}, {lon:.4f})..."):
                    preview, p_status = fetch_raw_facilities(lat, lon, tz_name, event_start, event_end)
                if preview is None:
                    st.warning(f"Preview failed: {p_status}")
                else:
                    st.session_state["preview_facilities"] = preview[:30]
                    st.success(f"Loaded {len(preview)} facilities for ({lat:.4f}, {lon:.4f}).")

    facility_mode = "selected" if facility_mode_label == "Only Selected Facilities" else "all"
    selected_ids: List[str] = []
    if facility_mode == "selected":
        preview_list = st.session_state.get("preview_facilities", [])
        if preview_list:
            options_map = {
                f"{item['name']} (ID: {item['id']} | ${item['rate_usd']} | {item['available_spaces']} spots)": str(item["id"])
                for item in preview_list
                if item.get("id")
            }
            chosen_labels = st.multiselect("Pick specific garages/lots to watch", list(options_map.keys()))
            selected_ids = [options_map[lbl] for lbl in chosen_labels]
        else:
            manual_ids = st.text_input(
                "Facility IDs (comma-separated, or click 'Preview Live Facilities' first)",
                placeholder="e.g. 140828, 155973",
            )
            selected_ids = [x.strip() for x in manual_ids.split(",") if x.strip()]

    st.write("")
    if st.button("Save Watch Job", type="primary", use_container_width=True):
        if not venue_name.strip():
            st.error("Please enter a Venue Name.")
        elif float(lat) == 0.0 and float(lon) == 0.0:
            st.error("Latitude and Longitude cannot both be 0.0. Press Enter after typing a known venue or enter its coordinates.")
        else:
            problem = window_problem(event_start, event_end)
            if problem:
                problem += " Tick 'Ends after midnight' if it finishes the next day."
            try:
                ZoneInfo(tz_name)
            except Exception as exc:
                problem = problem or f"Invalid timezone: {exc}"
            if problem:
                st.error(problem)
            else:
                now_iso = datetime.now(ZoneInfo("UTC")).isoformat()
                with get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO watch_jobs (
                            venue_name, lat, lon, timezone, event_start_local, event_end_local,
                            interval_mins, low_spot_threshold, facility_mode, selected_ids_json,
                            ignore_window, active, created_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                        """,
                        (
                            venue_name.strip(),
                            float(lat),
                            float(lon),
                            tz_name,
                            event_start.strip(),
                            event_end.strip(),
                            int(interval_mins),
                            int(low_spot_threshold),
                            facility_mode,
                            json.dumps(selected_ids),
                            1 if ignore_window else 0,
                            now_iso,
                        ),
                    )
                    conn.commit()
                st.success(f"Saved {venue_name.strip()} at ({lat:.4f}, {lon:.4f}) [{tz_name}].")
                st.rerun()


def data_signature() -> str:
    """Changes whenever something worth showing changes (new alert, job status, new data)."""
    with get_conn() as conn:
        a = conn.execute("SELECT IFNULL(MAX(id), 0) FROM alerts").fetchone()[0]
        j = conn.execute(
            "SELECT group_concat(id || ':' || active || ':' || last_status || ':' || IFNULL(last_hash, ''), '|') FROM watch_jobs"
        ).fetchone()[0]
        c = conn.execute("SELECT value FROM app_state WHERE key = 'cooldown_until_utc'").fetchone()
    return f"{a}#{j}#{c[0] if c else ''}"


def auto_refresh() -> None:
    """Every AUTO_REFRESH_SECONDS, reload the page if new data has arrived (not while adding a venue)."""
    if not hasattr(st, "fragment"):
        st.caption("Auto-update needs Streamlit 1.37+: run  pip install -U streamlit")
        return

    @st.fragment(run_every=AUTO_REFRESH_SECONDS)
    def _watch() -> None:
        if (data_signature() != st.session_state.get("_sig")
                and st.session_state.get("nav_page") != "Add Venue"):
            st.rerun()
        st.caption(f"Live: updates by itself every {AUTO_REFRESH_SECONDS}s "
                   f"(last look {datetime.now(ZoneInfo(DISPLAY_TZ)):%H:%M:%S} Lagos)")

    _watch()


def render_app() -> None:
    st.set_page_config(page_title="EventWatch — Supervisor Console", layout="wide")
    st.markdown(READABLE_BW_CSS, unsafe_allow_html=True)
    init_db()
    ensure_background_worker()
    st.session_state["_sig"] = data_signature()

    with get_conn() as conn:
        unacked_alerts = conn.execute(
            "SELECT * FROM alerts WHERE acknowledged = 0 ORDER BY id DESC"
        ).fetchall()
        all_alerts = conn.execute(
            "SELECT * FROM alerts ORDER BY id DESC LIMIT 80"
        ).fetchall()
        jobs = conn.execute("SELECT * FROM watch_jobs ORDER BY id DESC").fetchall()

    nav_options = ["Dashboard", "Add Venue", "Active Jobs", "Alerts", "Settings"]
    if "nav_page" not in st.session_state:
        st.session_state["nav_page"] = "Dashboard"

    def _go(key: str) -> None:
        if st.session_state.get(key):
            st.session_state["nav_page"] = st.session_state[key]

    # keep both menus showing the current page
    st.session_state["nav_sidebar"] = st.session_state["nav_page"]
    st.session_state["nav_top"] = st.session_state["nav_page"]

    with st.container(key="mobile_nav"):      # hidden on desktop by CSS
        st.radio("Menu", nav_options, key="nav_top", horizontal=True,
                 label_visibility="collapsed", on_change=_go, args=("nav_top",))

    with st.sidebar:
        st.markdown("### EventWatch")
        st.caption("PARKING AVAILABILITY MONITOR")
        st.divider()
        st.radio("Navigation", nav_options, key="nav_sidebar",
                 label_visibility="collapsed", on_change=_go, args=("nav_sidebar",))
        st.divider()
        st.markdown(f"**{USER_NAME}**")
        st.caption(USER_ROLE)

    top1, top2, top3 = st.columns([4.2, 1.3, 1.5])
    with top1:
        search_q = st.text_input(
            "Search venues, lots, or alerts...",
            placeholder="Search venues, lots, or alerts...",
            label_visibility="collapsed",
        ).strip().lower()
    with top2:
        st.markdown(f"<div style='padding-top:6px;'>Unread: <b>{len(unacked_alerts)}</b></div>", unsafe_allow_html=True)
    with top3:
        if st.button("Acknowledge All", use_container_width=True):
            with get_conn() as conn:
                conn.execute("UPDATE alerts SET acknowledged = 1 WHERE acknowledged = 0")
                conn.commit()
            st.rerun()

    page = st.session_state["nav_page"]
    h1, h2 = st.columns([3.5, 2.5])
    with h1:
        st.markdown(f"## {page}")
        st.caption("Event parking inventory monitoring, scarcity alerts, and job schedules")
    with h2:
        act1, act2 = st.columns(2)
        with act1:
            if st.button("Poll Due Jobs", use_container_width=True):
                cnt = poll_due_jobs(force_all=False)
                cd = cooldown_until()
                st.toast(f"Paused (SpotHero blocked) until {fmt_local(cd.isoformat())}" if cd else f"Polled {cnt} due job(s).")
                st.rerun()
        with act2:
            if st.button("+ Add Venue", use_container_width=True):
                st.session_state["nav_page"] = "Add Venue"
                st.rerun()

    auto_refresh()

    newest_unacked = max((int(a["id"]) for a in unacked_alerts), default=0)
    if (newest_unacked > st.session_state.get("_beeped_id", 0)
            and st.session_state.get("sound_enabled", True)):
        play_alarm_sound()          # beep once per new alert, not on every refresh
    st.session_state["_beeped_id"] = max(newest_unacked, st.session_state.get("_beeped_id", 0))

    all_lots: List[Dict[str, Any]] = []
    low_spot_lots_count = 0
    latest_check_str = "Never"
    latest_check_dt: Optional[datetime] = None

    for j in jobs:
        if j["last_checked_utc"]:
            try:
                dt = datetime.fromisoformat(j["last_checked_utc"])
                if latest_check_dt is None or dt > latest_check_dt:
                    latest_check_dt = dt
            except Exception:
                pass
        snap = json.loads(j["last_snapshot_json"] or "[]")
        thresh = int(j["low_spot_threshold"])
        for lot in snap:
            spots = lot.get("available_spaces")
            if isinstance(spots, int) and 0 <= spots <= thresh:
                low_spot_lots_count += 1
            all_lots.append(
                {
                    **lot,
                    "venue_name": j["venue_name"],
                    "event_start_local": j["event_start_local"],
                    "threshold": thresh,
                }
            )

    if latest_check_dt is not None:
        latest_check_str = latest_check_dt.astimezone(ZoneInfo(DISPLAY_TZ)).strftime("%H:%M:%S") + " Lagos"

    active_jobs = [j for j in jobs if int(j["active"]) == 1]
    unique_venues = len({str(j["venue_name"]).strip().lower() for j in active_jobs})

    def _card(title: str, value: Any, sub: str, big_style: str = "") -> str:
        return (f'<div class="blk-box"><div class="blk-sub">{title}</div>'
                f'<div class="blk-big"{big_style}>{value}</div><div class="blk-sub">{sub}</div></div>')

    st.markdown(
        '<div class="kpi-grid">'
        + _card("Active Alerts", len(unacked_alerts), "Unacknowledged alarms")
        + _card("Low Spot Lots", low_spot_lots_count, "At or below threshold")
        + _card("Watched Venues", unique_venues, f"{len(active_jobs)} active of {len(jobs)} job(s)")
        + _card("Last Sync", latest_check_str, "Background poller active", ' style="font-size:1.25rem;"')
        + "</div>",
        unsafe_allow_html=True,
    )

    cd = cooldown_until()
    streak = int(state_get("fail_streak", "0") or 0)
    last_ok = fmt_local(state_get("last_ok_utc") or None)
    if cd:
        st.error(f"SpotHero is blocking requests ({state_get('last_error')}). All checks are paused until "
                 f"{fmt_local(cd.isoformat())} so the block doesn't get longer. Figures below are from the last "
                 f"good check ({last_ok}).")
    elif streak >= 3:
        st.warning(f"SpotHero has failed the last {streak} checks (since {fmt_local(state_get('first_fail_utc') or None)}). "
                   f"Last error: {state_get('last_error')}. Figures below are from the last good check ({last_ok}).")

    if page == "Add Venue":
        render_add_venue_view()

    elif page == "Dashboard":
        st.markdown(
            '<div class="blk-box"><h4>Recent Alerts</h4>'
            '<div class="blk-sub">Scarcity, sellout, reopen, and price shift alarms</div></div>',
            unsafe_allow_html=True,
        )
        filtered_alerts = [
            a for a in all_alerts
            if not search_q
            or search_q in str(a["venue_name"]).lower()
            or search_q in str(a["message"]).lower()
            or search_q in str(a["facility_name"]).lower()
        ][:8]

        if not filtered_alerts:
            st.info("No alarms triggered yet.")
        else:
            for al in filtered_alerts:
                al_id = int(al["id"])
                is_ack = int(al["acknowledged"]) == 1
                with st.container(border=True):
                    c1, c2, c3 = st.columns([3.6, 1.3, 1.0])
                    with c1:
                        st.markdown(f"**[{al['severity']}] {al['venue_name']}** ({al['event_start_local']})")
                        st.write(al["message"])
                    with c2:
                        st.caption(fmt_local(al['created_at_utc']))
                    with c3:
                        if not is_ack:
                            if st.button("Acknowledge", key=f"dash_ack_{al_id}", use_container_width=True):
                                with get_conn() as conn:
                                    conn.execute("UPDATE alerts SET acknowledged = 1 WHERE id = ?", (al_id,))
                                    conn.commit()
                                st.rerun()
                        else:
                            st.caption("Acknowledged")

        st.markdown(
            '<div class="blk-box"><h4>Monitored Parking Lots</h4>'
            '<div class="blk-sub">Latest snapshot across watched venues</div></div>',
            unsafe_allow_html=True,
        )
        filtered_lots = [
            lot for lot in all_lots
            if not search_q
            or search_q in str(lot.get("name", "")).lower()
            or search_q in str(lot.get("venue_name", "")).lower()
        ]
        if not filtered_lots:
            st.info("No parking snapshot yet. Add a venue or run Poll Due Jobs.")
        else:
            table_rows = []
            for lot in filtered_lots[:25]:
                spots = lot.get("available_spaces")
                thresh = int(lot.get("threshold") or 5)
                if not lot.get("available") or spots == 0:
                    status_lbl = "SOLD OUT"
                elif isinstance(spots, int) and spots <= thresh:
                    status_lbl = "LOW SPOTS"
                else:
                    status_lbl = "AVAILABLE"
                table_rows.append(
                    {
                        "Facility": lot.get("name"),
                        "Venue": lot.get("venue_name"),
                        "Event Start": lot.get("event_start_local"),
                        "Spots Left": spots,
                        "Rate": f"${lot.get('rate_usd')}" if lot.get("rate_usd") is not None else "—",
                        "Status": status_lbl,
                    }
                )
            st.dataframe(table_rows, use_container_width=True, hide_index=True)

    elif page == "Active Jobs":
        if st.button("Force Poll All Active Now"):
            cnt = poll_due_jobs(force_all=True)
            st.toast(f"Force-polled {cnt} job(s).")
            st.rerun()

        for job in jobs:
            job_id = int(job["id"])
            mode_str = (
                f"Selected ({len(json.loads(job['selected_ids_json'] or '[]'))})"
                if job["facility_mode"] == "selected"
                else "All (Top 15)"
            )
            try:
                s_dt = datetime.strptime(job["event_start_local"], "%Y-%m-%d %H:%M")
                e_dt = datetime.strptime(job["event_end_local"], "%Y-%m-%d %H:%M")
                when = f"{s_dt:%b %d, %H:%M} to {e_dt:%H:%M}" + (" (+1 day)" if e_dt.date() > s_dt.date() else "")
            except Exception:
                when = f"{job['event_start_local']} to {job['event_end_local']}"
            title = f"#{job_id} · {job['venue_name']} · {when}"
            full_status = str(job["last_status"])
            short_status = ("Error" if full_status.startswith(("Error", "Not sent"))
                            else "Finished" if full_status.startswith("Finished")
                            else "OK" if full_status.startswith("OK")
                            else full_status.split(" (")[0][:20])
            with st.expander(title, expanded=True):
                st.caption(f"{job['timezone']} · every {job['interval_mins']} min · {mode_str} · "
                           f"low-spot alert at {job['low_spot_threshold']} or fewer · {full_status}")
                m1, m2, m3 = st.columns(3)
                m1.metric("Status", short_status)
                m2.metric("Active", "Yes" if job["active"] else "Paused")
                lc = job["last_checked_utc"]
                m3.metric("Last Checked", (fmt_local(lc)[5:16] if lc else "Never"))   # "12-08 18:05" Lagos
                if str(job["last_status"]).startswith(("Error", "Not sent")):
                    st.error(str(job["last_status"]))   # full message; the card above cuts it off

                c1, c2, c3 = st.columns(3)
                with c1:
                    if st.button("Pause / Resume", key=f"tog_{job_id}", use_container_width=True):
                        new_val = 0 if job["active"] else 1
                        with get_conn() as conn:
                            conn.execute("UPDATE watch_jobs SET active = ? WHERE id = ?", (new_val, job_id))
                            conn.commit()
                        st.rerun()
                with c2:
                    if st.button("Poll Now", key=f"now_{job_id}", use_container_width=True):
                        with get_conn() as conn:
                            conn.execute("UPDATE watch_jobs SET last_checked_utc = NULL WHERE id = ?", (job_id,))
                            conn.commit()
                        poll_due_jobs(force_all=False)
                        st.rerun()
                with c3:
                    if st.button("Delete", key=f"del_{job_id}", use_container_width=True):
                        with get_conn() as conn:
                            conn.execute("DELETE FROM watch_jobs WHERE id = ?", (job_id,))
                            conn.execute("DELETE FROM alerts WHERE job_id = ?", (job_id,))
                            conn.commit()
                        st.rerun()

                with st.form(key=f"edit_{job_id}", border=False):
                    try:
                        old_s = datetime.strptime(job["event_start_local"], "%Y-%m-%d %H:%M")
                        old_e = datetime.strptime(job["event_end_local"], "%Y-%m-%d %H:%M")
                    except Exception:
                        old_s = old_e = datetime.combine(date.today(), dtime(18, 0))
                    new_start, new_end = date_time_pickers(
                        f"edit{job_id}", old_s.date(), old_s.time(), old_e.time(), old_e.date() > old_s.date()
                    )
                    save_times = st.form_submit_button("Save Times")
                    if save_times:
                        problem = window_problem(new_start, new_end)
                        if problem:
                            st.error(problem + " Tick 'Ends after midnight' if it finishes the next day.")
                        else:
                            with get_conn() as conn:
                                conn.execute(
                                    "UPDATE watch_jobs SET event_start_local = ?, event_end_local = ?, "
                                    "last_checked_utc = NULL, last_status = 'Pending', active = 1 WHERE id = ?",
                                    (new_start.strip(), new_end.strip(), job_id),
                                )
                                conn.commit()
                            st.success("Times saved. It will be checked on the next poll.")
                            st.rerun()

                snap = json.loads(job["last_snapshot_json"] or "[]")
                if snap:
                    st.dataframe(snap, use_container_width=True, hide_index=True)

    elif page == "Alerts":
        for al in all_alerts:
            with st.container(border=True):
                st.markdown(f"**[{al['severity']}] {al['venue_name']}** ({al['event_start_local']})")
                st.write(al["message"])
                st.caption(fmt_local(al['created_at_utc']))

    elif page == "Settings":
        st.session_state["sound_enabled"] = st.checkbox(
            "Play browser beep when unread alarms exist",
            value=st.session_state.get("sound_enabled", True),
        )
        if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
            st.success("Telegram alerts: connected.")
        else:
            st.info("Telegram alerts: not connected (waiting for approval). To switch on later, set "
                    "`TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` and restart the app.")
        st.divider()
        ready = sum(geo_is_cached(q) for _, q, _ in TEAM_VENUES)
        st.markdown(f"**Venue locations ready:** {ready} of {len(TEAM_VENUES)}")
        st.caption("Run this once before the demo. It looks up every team venue on the map (about 1 per second) "
                   "and saves them, so adding a venue works instantly even if the map service is slow.")
        if st.button("Preload all venue locations"):
            bar = st.progress(0.0)
            missing: List[str] = []
            for i, (name, query, _) in enumerate(TEAM_VENUES, 1):
                if not geo_is_cached(query):
                    if not geocode_venue(query):
                        missing.append(name)
                    time.sleep(1.1)          # OpenStreetMap allows 1 lookup per second
                bar.progress(i / len(TEAM_VENUES), text=f"{i}/{len(TEAM_VENUES)}: {name}")
            if missing:
                st.warning("Not found (type their coordinates by hand when adding): " + ", ".join(missing))
            else:
                st.success("All venue locations saved.")
        st.divider()
        if st.button("Clear SpotHero pause now"):
            state_set(cooldown_until_utc="", block_strikes=0)
            st.rerun()


if __name__ == "__main__":
    render_app()
