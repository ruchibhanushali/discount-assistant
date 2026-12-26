"""Saves each deal in a local database first, then sends it to n8n.
If n8n is down, the deal waits here and is sent with the next one or at the next start."""
import json
import os
import sqlite3
import threading
from pathlib import Path

import httpx

LOCK = threading.Lock()


def _db():
    db = sqlite3.connect(os.getenv("DEALS_DB", str(Path(__file__).parent.parent / "deals.db")))
    db.execute("CREATE TABLE IF NOT EXISTS deals (id TEXT PRIMARY KEY, data TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0)")
    return db


def save(deal: dict):
    db = _db()
    with db:
        db.execute("INSERT OR IGNORE INTO deals (id, data) VALUES (?, ?)", (deal["deal_id"], json.dumps(deal)))
    db.close()


def send_waiting() -> int:
    """Send every unsent deal. Returns how many are still waiting."""
    url = os.getenv("N8N_WEBHOOK_URL")
    with LOCK:
        db = _db()
        waiting = db.execute("SELECT id, data FROM deals WHERE sent = 0 ORDER BY rowid").fetchall()
        left = len(waiting)
        for deal_id, data in waiting if url else []:
            try:
                r = httpx.post(url, json=json.loads(data), timeout=15,
                               headers={"x-shop-secret": os.getenv("N8N_SECRET", "")})
                r.raise_for_status()
            except httpx.HTTPError as e:
                print("n8n not reachable, will retry later:", type(e).__name__)
                break
            with db:
                db.execute("UPDATE deals SET sent = 1 WHERE id = ?", (deal_id,))
            left -= 1
        db.close()
    return left
