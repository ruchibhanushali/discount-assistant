# Discount assistant

An AI sales assistant that handles discount requests without losing the shop money.

Customers pick one or more lamps and bargain for them together in a chat box. The AI does the talking, Python decides every price, and agreed deals go to HubSpot through n8n.

[![Watch the 65-second demo](docs/demo.png)](docs/demo.mp4)

**[Watch the 65-second demo](docs/demo.mp4)** (with sound): two lamps, one bargain, a failed trick, and the deal landing in HubSpot through n8n.

## How it works

```mermaid
flowchart LR
    A[Customer chat] --> B[Python service<br>sets the price]
    B <--> C[Gemini<br>writes the reply]
    B -- Deal agreed --> D[(Saved locally)]
    D --> E[n8n webhook]
    E --> F[HubSpot<br>customer and deal]
```

1. Python reads the customer's message: is there an offer, and is it a trick?
2. Gemini chooses how much to give way (hold, small or big) and writes a reply with `{PRICE}` where the price goes.
3. Python works out the new price, keeps it above the minimum and fills it in.
4. If Gemini is slow, Python asks a second time after 2 seconds. After 5 seconds it uses a ready-made reply, so nobody is left waiting.
5. When the customer accepts, the deal is saved, then sent to n8n, which adds the customer and deal to HubSpot.

## Why the AI can't give money away

- **It never knows the minimum price.** That number stays in Python, so there is nothing to leak.
- **Several lamps, one safe price.** Different lamps are sold as a set. The set's minimum is the lamps' minimums added up.
- **It can't set a price.** It only picks hold, small or big.
- **Its replies are checked.** If it names another price, offers a freebie, percentage, refund or warranty, mentions delivery, or calls a price final too early, the reply is replaced.
- **The browser can't set a price either.** The deal always uses the price stored on the server.

## Tests

After the setup below, `pip install pytest` and `python -m pytest -q` runs 44 tests, including 50,000 random hostile chats where the price must never go below the minimum. They use stand-ins for Gemini and HubSpot.

## Run it

You need Python 3.10 or newer.

```bash
git clone https://github.com/ruchibhanushali/discount-assistant.git
cd discount-assistant
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --env-file .env
```

Open http://127.0.0.1:8000. With no keys it uses fixed replies, so you can try it straight away.

**Add Gemini:** put your key in `.env` as `GEMINI_API_KEY`.

**Add HubSpot through n8n:**
1. Import `n8n/save-deal.json`.
2. In **New deal**, create a Header Auth credential: name `x-shop-secret`, value any long random text.
3. In both HubSpot steps, add a HubSpot service key that can read and write contacts and deals, then check the stage in **Save deal**.
4. Activate the workflow. Put its production URL and the same secret in `.env` as `N8N_WEBHOOK_URL` and `N8N_SECRET`.

## Current limits

- Changing the order starts the bargaining again from the list price.
- Prices are in rupees. HubSpot shows deals in your account's own currency, so set that to Indian rupees.
- `DAILY_AI_LIMIT` counts messages. A slow message can use two Gemini calls.
- Chats are kept in memory, so restarting the service ends them.
- If n8n saves a deal but its answer is lost, the retry can create a second copy in HubSpot. The deal ID is in the name, so duplicates are easy to spot.
- Trick detection is a word list plus the AI's judgement. It will miss some, but a missed trick still can't push the price below the minimum.
- The AI is told not to invent product details, but code can't check every fact. It answers from the `facts` in `catalog.json`, so keep those complete.
- "Locked" means the price is agreed. There is no payment step.

Tara Lamps and its products are made up.
