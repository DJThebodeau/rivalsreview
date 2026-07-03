# Rivals Report

Community player reputation tracker for Marvel Rivals.

## Project structure

```
marvelrivals-tracker/
├── main.py                 # FastAPI backend
├── requirements.txt
├── .env                    # API key — never commit this
├── rivals.db               # SQLite DB (auto-created on first run)
├── nginx.conf              # Drop into /etc/nginx/sites-available/
├── rivals-report.service   # systemd unit for venom
└── static/
    ├── index.html          # Homepage / search
    └── player.html         # Dynamic player page
```

## Setup

### 1. Clone / copy to venom

```bash
scp -r marvelrivals-tracker/ user@venom:~/
```

### 2. Install dependencies

```bash
cd ~/marvelrivals-tracker
pip install --user -r requirements.txt
```

### 3. Create .env

```bash
echo "MARVEL_RIVALS_API_KEY=your_key_here" > .env
chmod 600 .env
```

### 4. Run locally to test

```bash
uvicorn main:app --reload
# → http://localhost:8000
```

### 5. Wire up NGINX (on venom)

```bash
sudo cp nginx.conf /etc/nginx/sites-available/rivals-report
sudo ln -s /etc/nginx/sites-available/rivals-report /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

### 6. Set up systemd service

Edit `rivals-report.service` — replace YOUR_USER with your actual username.

```bash
sudo cp rivals-report.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable rivals-report
sudo systemctl start rivals-report
```

## API endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/player/{username}` | Fetch player stats (cached 5 min) |
| GET | `/api/votes/{username}` | Get all vote counts for a player |
| POST | `/api/votes` | Cast a vote `{ player_username, tag }` |
| GET | `/api/tags` | List valid tags and their labels |

## Adding / changing tags

Edit `VALID_TAGS` and `TAG_LABELS` in `main.py`, and the `tagDefs` arrays in `static/player.html`.

## Upgrading the cache

The in-memory player cache resets on restart. For persistence, swap it for a
`player_cache` DB table (already in the schema) — the backend writes to it on
every lookup and reads from it first.

The in-memory vote dedup (`vote_log`) also resets on restart. To persist it,
add a `UNIQUE(player, voter_ip, tag)` constraint to the `votes` table and
catch the IntegrityError instead.
