import json
import os
import re
import time
import uuid
from collections import OrderedDict, defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import deals, talker
from .pricing import DELIVERY, Session, named, next_price, open_order, read_message, safe_line

HERE = Path(__file__).parent
CATALOG = {p["id"]: p for p in json.loads((HERE / "catalog.json").read_text())}
SESSIONS: OrderedDict[str, Session] = OrderedDict()
HITS: dict[str, deque] = defaultdict(deque)
AI_DAY = {"day": "", "used": 0}


@asynccontextmanager
async def lifespan(_):
    deals.send_waiting()
    yield


app = FastAPI(title="Discount assistant", lifespan=lifespan)


class Start(BaseModel):
    items: dict[str, Annotated[int, Field(ge=1, le=20)]] = Field(min_length=1)  # {"cane": 1, "paper": 2}


class Message(BaseModel):
    session: str
    text: str = Field(min_length=1, max_length=300)


class Accept(BaseModel):
    session: str
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=120, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def slow_down(request: Request, kind: str, per_minute=20):
    """Each kind is counted apart, so picking lamps never uses up a customer's chat messages."""
    hits, now = HITS[f"{kind} {request.client.host if request.client else '?'}"], time.time()
    while hits and hits[0] < now - 60:
        hits.popleft()
    if len(hits) >= per_minute:
        raise HTTPException(429, "That was a lot at once. Try again in a minute.")
    hits.append(now)


def ai_allowed() -> bool:
    today = time.strftime("%Y-%m-%d")
    if AI_DAY["day"] != today:
        AI_DAY.update(day=today, used=0)
    if AI_DAY["used"] >= int(os.getenv("DAILY_AI_LIMIT", "200")):
        return False
    AI_DAY["used"] += 1
    return True


def find(session_id: str) -> Session:
    s = SESSIONS.get(session_id)
    if not s:
        raise HTTPException(404, "This chat has expired. Pick a lamp to start again.")
    return s


def view(s: Session, reply: str | None = None) -> dict:
    """Everything the browser is told. The minimum price is not in here."""
    return {"session": s.id, "price": s.price, "total": s.price * s.qty, "list": s.product["list"],
            "mixed": s.mixed, "left": s.left, "reply": reply}


@app.get("/favicon.ico", status_code=204)
def favicon():
    return None


@app.get("/")
def page():
    # An old saved copy of the page can't talk to a newer shop, so browsers must check first
    return FileResponse(HERE / "static" / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/products")
def products():
    return [{k: p[k] for k in ("id", "name", "about", "list")} for p in CATALOG.values()]


@app.post("/api/start")
def start(body: Start, request: Request):
    slow_down(request, "start", 120)  # no AI here, so it can be generous
    if any(i not in CATALOG for i in body.items):
        raise HTTPException(404, "No such product")
    if sum(body.items.values()) > 20:
        raise HTTPException(400, "You can order up to 20 lamps at a time.")
    lamps = [(p, body.items[i]) for i, p in CATALOG.items() if i in body.items]
    s = open_order(uuid.uuid4().hex, lamps)
    SESSIONS[s.id] = s
    while len(SESSIONS) > 2000:
        SESSIONS.popitem(last=False)
    if s.mixed:
        names = [named(p, n).lower() for p, n in lamps]
        what = f"{', '.join(names[:-1])} and {names[-1]} come to ₹{s.price:,} together."
    else:
        what = f"The {s.product['name'].lower()} is ₹{s.price:,} each."
    reply = f"Hi! {what} Is there a price you had in mind?"
    s.log.append(("You", reply))
    return view(s, reply)


@app.post("/api/message")
def message(body: Message, request: Request):
    slow_down(request, "message")
    s = find(body.session)
    if s.deal_id:
        raise HTTPException(409, "This deal is already done.")
    if s.left <= 0:
        raise HTTPException(409, "That was the final price. You can still take it.")
    text = body.text.strip()
    read, before = read_message(s, text), s.price
    ai = (talker.ask_gemini(s, read, text) if ai_allowed() else None) or talker.fallback(read, text)
    tricked = next_price(s, read, ai.get("move"), ai.get("trick") is True)
    kind = "trick" if tricked else "accept" if read.accept else "last" if s.left == 0 else "delivery" if DELIVERY.search(text) else "down" if s.price < before else "hold"
    reply = safe_line(ai.get("reply"), s, read.offer) or safe_line(talker.fixed_line(kind, s.mixed), s, read.offer, fixed=True)
    s.log += [("Customer", text), ("You", reply)]
    return view(s, reply)


@app.post("/api/accept")
def accept(body: Accept, request: Request, later: BackgroundTasks):
    slow_down(request, "accept")
    s = find(body.session)
    if not s.deal_id:  # pressing the button twice makes one deal
        s.deal_id = "D-" + uuid.uuid4().hex[:8]
        deals.save({  # the price comes from our session, never from the browser
            "deal_id": s.deal_id, "name": re.sub(r"\s+", " ", body.name).strip(), "email": body.email.strip().lower(),
            "product": s.product["name"], "qty": s.qty, "price_each": s.price, "total": s.price * s.qty,
            "list_total": s.product["list"] * s.qty, "tricks": s.tricks,
        })
        later.add_task(deals.send_waiting)
    return {"deal_id": s.deal_id, "total": s.price * s.qty}
