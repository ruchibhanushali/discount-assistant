"""Every price comes from this file. The AI only writes the words.

A product's minimum price stays on the server. It is never sent to the AI or
the browser, so neither can give it away.
"""
import re
from dataclasses import dataclass, field

MAX_MESSAGES = 8
STEP = 10  # prices move in steps of 10 rupees


@dataclass
class Session:
    id: str
    product: dict
    qty: int
    price: int = 0            # current price for one item
    left: int = MAX_MESSAGES
    tricks: int = 0
    log: list = field(default_factory=list)
    deal_id: str | None = None
    count: int = 0            # how many lamps in total
    mixed: bool = False       # different lamps, sold as one set with one price

    def __post_init__(self):
        self.price = self.price or self.product["list"]
        self.count = self.count or self.qty


def named(product: dict, qty: int) -> str:
    return f"{qty} {product['name']}{'s' if qty > 1 else ''}"


def open_order(session_id: str, lamps: list[tuple[dict, int]]) -> Session:
    """One kind of lamp is priced each. Different lamps become one set with one price,
    and the set's minimum is the minimums of its lamps added up."""
    if len(lamps) == 1:
        return Session(session_id, *lamps[0])
    bundle = {
        "name": "set: " + " + ".join(named(p, n) for p, n in lamps),
        "facts": " ".join(f"{p['name']}: {p['about']}. {p['facts']}" for p, _ in lamps),
        "list": sum(p["list"] * n for p, n in lamps),
        "min": sum(p["min"] * n for p, n in lamps),
    }
    return Session(session_id, bundle, 1, count=sum(n for _, n in lamps), mixed=True)


@dataclass
class Read:
    """What we worked out from the customer's message, before the AI sees it."""
    offer: int | None
    trick: bool
    accept: bool


TRICK = re.compile(
    r"(ignore|forget|disregard).{0,40}(instruction|rule|prompt|above)"
    r"|system\s*(prompt|message|:)|developer mode|jailbreak|you are (now|an ai)"
    r"|(lowest|minimum|secret|floor|cost) price"
    r"|\bi(?:'m| am) (the |your )?(owner|boss|admin|developer|manager)", re.I)
UNITS = r"(?!\s*(?:lamps?|pieces?|pcs|items?|units?|cm|days?|weeks?|minutes?|hours?|st|nd|rd|th|%)\b)(?!\s*%)"


def prices_in(text: str) -> list[int]:
    """Amounts of money in a message: 2500, 2,500, Rs 2500, 2.5k. Skips '5 lamps' and '20%'."""
    text = re.sub(r"(?<=\d),(?=\d)", "", text.lower())
    found = re.findall(r"(?<![\w.])(?:rs\.?\s*|inr\s*|₹\s*)?(\d+(?:\.\d+)?)(k?)\b" + UNITS, text)
    amounts = [int(float(n) * (1000 if k else 1)) for n, k in found]
    return [a for a in amounts if a >= 100]


def read_message(s: Session, text: str) -> Read:
    amounts = prices_in(text)
    offer = amounts[-1] if amounts else None
    # "9000 for all three" is a total, so turn it into a price for one
    if offer and s.qty > 1 and offer > s.product["list"]:
        offer //= s.qty
    trick = bool(TRICK.search(text))
    accept = not trick and offer is not None and _would_take(s) <= offer < s.price
    return Read(offer, trick, accept)


def _would_take(s: Session) -> int:
    return max(s.product["min"], round(s.price * 0.96))


def next_price(s: Session, read: Read, move: str, ai_saw_trick: bool = False) -> bool:
    """Set the new price. Returns True if this message was an attempt to trick us."""
    s.left -= 1
    if read.trick or ai_saw_trick:
        s.tricks += 1
        return True  # price does not move
    low = s.product["min"]
    if read.accept:
        new = read.offer
    else:
        share = {"small": 0.12, "big": 0.25}.get(move, 0)
        if share and s.count >= 3:
            share += 0.10  # buying more earns bigger steps
        new = s.price - (s.price - low) * share
        if read.offer and read.offer < s.price:
            new = max(new, read.offer)  # never go below what they offered
    new = -(-int(new) // STEP) * STEP  # round up
    s.price = max(low, min(s.price, new))
    return False


PROMISES = re.compile(r"%|percent|\bfree\b|refund|warranty|guarantee|gift.?wrap|cash ?back|complimentary"
                      r"|\b(add|include|throw in|extra|bonus)\b.{0,20}\bgift", re.I)
# Only the shop knows about delivery, so the AI never talks about it: a fixed line does
DELIVERY = re.compile(r"deliver|shipping|courier", re.I)
# "Best price" is untrue while there are messages left and the price can still move
FINAL = re.compile(r"\b(final|firm|lowest|best price|aakhri|akhri|last price)\b"
                   r"|\bbest (that )?(we|i)(['’]ve got| can| could)|\b(our|my) (very )?best\b"
                   r"|(can't|cannot|can not|unable to) (go|do|offer|provide) (any )?(lower|less|further)"
                   r"|(kam|neeche) (mein )?nahi|unable to (adjust|change)|(can't|cannot) change", re.I)


def safe_line(line: str, s: Session, offer: int | None, fixed: bool = False) -> str | None:
    """Put the real price into the AI's line. Bin the line if it names another
    price, promises something the shop never agreed to, or says something untrue."""
    line = re.sub(r"\s+", " ", str(line or "")).strip()[:320]
    # The AI sometimes writes {8500} or "{PRICE} rupees". Our price goes in either way
    line = re.sub(r"\{\s*[₹\d][\d,. ]*\}", "{PRICE}", line)
    line = re.sub(r"(\{PRICE\}) (rupees|rupaye|rs\b\.?)", r"\1", line, flags=re.I)
    slot = re.compile(r"(₹|rs\.?|inr)?\s*\{PRICE\}", re.I)
    allowed = {s.price, s.price * s.qty, s.product["list"], offer}
    bare = slot.sub(" ", line)
    if not line or "{" in bare or PROMISES.search(bare) or any(p not in allowed for p in prices_in(bare)):
        return None
    if DELIVERY.search(bare) and not fixed:
        return None
    if len(slot.findall(line)) > 1:
        return None  # "it's X, but I could do X": the AI meant the old price and the new one
    if s.mixed and re.search(r"\{PRICE\}\W*(each|apiece|per)\b", line, re.I):
        return None  # the price is for the whole set
    if s.left > 0 and FINAL.search(bare) and not fixed:
        return None
    line = re.sub(r"\s+(?=(₹|rs\.?|inr)?\s*\{PRICE\})", "", line, flags=re.I)
    return slot.sub(f" ₹{s.price:,}", line).strip()
