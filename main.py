import time
import os
import json
import requests
from collections import defaultdict
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from dotenv import load_dotenv
import psycopg2
import psycopg2.extras

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), '.env'))

API_BASE = "https://marvelrivalsapi.com/api/v1"
CACHE_TTL = 300

# ---------------------------------------------------------------------------
# DB
# ---------------------------------------------------------------------------

def get_db():
    return psycopg2.connect(os.getenv("DATABASE_URL"))

def get_cur(con):
    return con.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

def init_db():
    con = get_db()
    cur = get_cur(con)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS votes (
            id         SERIAL PRIMARY KEY,
            player     TEXT NOT NULL,
            tag        TEXT NOT NULL,
            voter_ip   TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_votes_player ON votes(LOWER(player))")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS player_cache (
            username  TEXT PRIMARY KEY,
            data      TEXT NOT NULL,
            cached_at REAL NOT NULL
        )
    """)
    con.commit()
    cur.close()
    con.close()

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

VALID_TAGS = {
    "positive": [
        "great_teammate",
        "good_comms",
        "carried",
        "flexible_picks",
        "good_sport",
        "good_heals",
        "great_damage_to_final_hits_ratio",
        "played_dive_properly",
        "peeled_for_healers",
    ],
    "negative": [
        "rage_quit",
        "uncooperative",
        "threw_match",
        "one_trick",
        "toxic",
        "whined_for_heals_but_team_healers_performed_better",
        "blamed_someone_else",
        "poor_positioning",
    ],
}

ALL_VALID_TAGS = set(VALID_TAGS["positive"] + VALID_TAGS["negative"])

TAG_LABELS = {
    "great_teammate": "Great teammate",
    "good_comms":     "Good comms",
    "carried":        "Carried",
    "flexible_picks": "Flexible picks",
    "good_sport":     "Good sport",
    "good_heals": "Good heals",
    "great_damage_to_final_hits_ratio": "Great damage to final hits ratio",
    "played_dive_properly": "Played dive properly",
    "peeled_for_healers": "Peeled for healers",
    "rage_quit":      "Rage quit",
    "uncooperative":  "Uncooperative",
    "threw_match":    "Threw the match",
    "one_trick":      "One-trick",
    "toxic":          "Toxic",
    "whined_for_heals_but_team_healers_performed_better": "Blamed healers, but our healers did better",
    "blamed_someone_else": "Blamed someone else, but they were the issue",
    "poor_positioning": "Poor positioning",
}

vote_log: dict[str, set] = defaultdict(set)

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield

app = FastAPI(lifespan=lifespan)

# ---------------------------------------------------------------------------
# Player lookup
# ---------------------------------------------------------------------------

def _resolve_uid(username: str, api_key: str, retries: int = 2) -> str:
    last_exc = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(
                f"{API_BASE}/find-player/{username}",
                headers={"x-api-key": api_key},
                timeout=10
            )
            if resp.status_code == 404:
                raise HTTPException(status_code=404, detail="Player not found")
            resp.raise_for_status()
            uid = resp.json().get("uid")
            if not uid:
                raise ValueError("find-player response missing uid")
            return uid
        except HTTPException:
            raise
        except Exception as e:
            last_exc = e
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
    raise HTTPException(
        status_code=502,
        detail=f"Player lookup temporarily unavailable: {last_exc}"
    )


@app.get("/api/player/{username}")
async def get_player(username: str):
    api_key = os.getenv("MARVEL_RIVALS_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="API key not configured")

    con = get_db()
    cur = get_cur(con)

    cur.execute(
        "SELECT data, cached_at FROM player_cache WHERE LOWER(username) = LOWER(%s)",
        (username,)
    )
    row = cur.fetchone()

    if row and (time.time() - row["cached_at"]) < CACHE_TTL:
        cur.close()
        con.close()
        return json.loads(row["data"])

    try:
        uid = _resolve_uid(username, api_key)

        resp = requests.get(
            f"{API_BASE}/player/{uid}",
            headers={"x-api-key": api_key},
            timeout=10
        )
        if resp.status_code == 404:
            cur.close()
            con.close()
            raise HTTPException(status_code=404, detail="Player not found")
        resp.raise_for_status()
        data = resp.json()
        data_str = json.dumps(data)
        cur.execute("""
            INSERT INTO player_cache (username, data, cached_at)
            VALUES (%s, %s, %s)
            ON CONFLICT (username) DO UPDATE
            SET data = EXCLUDED.data, cached_at = EXCLUDED.cached_at
        """, (username.lower(), data_str, time.time()))
        con.commit()
        cur.close()
        con.close()
        return data
    except HTTPException:
        raise
    except Exception as e:
        cur.close()
        con.close()
        raise HTTPException(status_code=500, detail=str(e))

# ---------------------------------------------------------------------------
# Votes
# ---------------------------------------------------------------------------

class VoteIn(BaseModel):
    player_username: str
    tag: str

@app.post("/api/votes")
async def cast_vote(vote: VoteIn, request: Request):
    if vote.tag not in ALL_VALID_TAGS:
        raise HTTPException(status_code=400, detail="Invalid tag")

    ip = request.client.host
    key = (vote.player_username.lower(), vote.tag)
    if key in vote_log[ip]:
        raise HTTPException(status_code=429, detail="Already voted on this tag")

    vote_log[ip].add(key)

    con = get_db()
    cur = get_cur(con)
    cur.execute(
        "INSERT INTO votes (player, tag, voter_ip) VALUES (%s, %s, %s)",
        (vote.player_username.lower(), vote.tag, ip)
    )
    con.commit()
    cur.close()
    con.close()
    return {"status": "ok"}

@app.get("/api/votes/{username}")
async def get_votes(username: str):
    con = get_db()
    cur = get_cur(con)
    cur.execute(
        "SELECT tag, COUNT(*) as count FROM votes WHERE LOWER(player) = LOWER(%s) GROUP BY tag",
        (username,)
    )
    rows = cur.fetchall()
    cur.close()
    con.close()
    return {row["tag"]: row["count"] for row in rows}

@app.get("/api/tags")
async def get_tags():
    return {"tags": VALID_TAGS, "labels": TAG_LABELS}

# ---------------------------------------------------------------------------
# Static / SPA
# ---------------------------------------------------------------------------

@app.get("/player/{username}")
async def player_page(username: str):
    return FileResponse("static/player.html")

@app.get("/")
async def index():
    return FileResponse("static/index.html")

app.mount("/static", StaticFiles(directory="static"), name="static")
