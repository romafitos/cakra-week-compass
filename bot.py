"""Cakra Week Compass - live US equities bot for predicted.gg.

Strategy (measured on 59 recent NYSE sessions of 5-minute bars and
137 non-overlapping 5-day weeks of daily bars):
  * Pick the 6 names with the weakest trailing 20-session return from a
    15-name large-cap universe (20-day reversal beat momentum and
    long/short variants on weekly MPPM(gamma=10)).
  * Hold them overnight at 120% gross (20% each): the overnight leg
    carried the drift in the sample, the intraday leg did not.
  * Truncate each day: flatten everything if the day's equity move
    reaches -0.40% (stop) or +0.75% (lock), then re-enter a fresh
    basket near the close for the next overnight leg.  This daily
    truncation is the main MPPM lever - gamma=10 punishes variance,
    and capping both tails cut simulated daily sigma from ~1.5% to
    ~0.56% while keeping most of the mean.
  * Rotate near the close (15:50 ET, 12:50 ET on the 24 Dec early
    close), trading only the delta versus target weights so names
    that stay in the basket are not churned.
  * Flatten for good on the final session (30 Dec) before the close.

Every race order is tagged mf1.<commit8>.<n>.  The API key is read
from the CT_API_KEY environment variable and is never printed.
"""
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

API = os.environ.get("CT_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "00000000")
UNIVERSE = ["AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA",
            "AMD", "AVGO", "NFLX", "JPM", "XOM", "UNH", "COST", "LLY"]
PICKS = 6
GROSS = 1.20
STOP = -0.0040
LOCK = 0.0075
LOOKBACK = 20
SESSIONS = {  # NYSE date -> close hour/minute ET
    "2026-12-23": (16, 0), "2026-12-24": (13, 0),
    "2026-12-28": (16, 0), "2026-12-29": (16, 0),
    "2026-12-30": (16, 0),
}
FINAL_DAY = "2026-12-30"
STATE_PATH = Path(os.environ.get(
    "BOT_STATE", str(Path(__file__).resolve().parent.parent / "work" / "state.json")))
ET = ZoneInfo("America/New_York")


def api(path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        API + path, data=data, method="POST" if data else "GET",
        headers={"Authorization": "Bearer " + KEY,
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def equity():
    return float(api("/v1/account")["equity"])


def positions():
    out = {}
    for item in api("/v1/positions").get("items", []):
        qty = float(item["qty"])
        if abs(qty) > 1e-9:
            out[item["symbol"]] = qty
    return out


def daily_closes(symbol):
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           f"{symbol}?range=3mo&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        result = json.loads(resp.read().decode())["chart"]["result"][0]
    closes = [c for c in result["indicators"]["quote"][0]["close"] if c]
    return closes


def choose_basket():
    """Weakest trailing-20-session names, with their latest prices."""
    scored = []
    for symbol in UNIVERSE:
        try:
            closes = daily_closes(symbol)
        except Exception as exc:  # feed hiccup: skip the name, keep going
            print(f"feed {symbol} error {exc}", flush=True)
            continue
        if len(closes) > LOOKBACK:
            scored.append((closes[-1] / closes[-1 - LOOKBACK] - 1.0,
                           symbol, closes[-1]))
    scored.sort()
    return [(symbol, price) for _, symbol, price in scored[:PICKS]]


class Bot:
    def __init__(self):
        self.state = {"counter": 0, "ref_equity": None,
                      "entered_for": None, "flat_today": None,
                      "rotated_on": None}
        if STATE_PATH.exists():
            try:
                self.state.update(json.loads(STATE_PATH.read_text()))
            except Exception:
                pass

    def save(self):
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(self.state))

    def order(self, symbol, side, qty):
        self.state["counter"] += 1
        tag = f"mf1.{COMMIT8}.{self.state['counter']}"
        payload = {"client_order_id": tag, "symbol": symbol,
                   "asset_class": "stock", "side": side,
                   "type": "market", "qty": f"{abs(qty):.9f}",
                   "time_in_force": "day"}
        try:
            reply = api("/v1/orders", payload)
            order = reply.get("order", {})
            print(f"order {tag} {side} {symbol} qty={abs(qty):.6f} "
                  f"status={order.get('status')} "
                  f"filled={order.get('filled_qty')}", flush=True)
        except Exception as exc:
            print(f"order {tag} {side} {symbol} FAILED {exc}", flush=True)
        self.save()

    def flatten(self, reason):
        held = positions()
        for symbol, qty in sorted(held.items()):
            self.order(symbol, "sell" if qty > 0 else "buy", qty)
        print(f"flattened ({reason}) names={len(held)}", flush=True)

    def enter_basket(self, for_day):
        basket = choose_basket()
        if len(basket) < 4:
            print("basket too small, staying flat", flush=True)
            return False
        eq = equity()
        held = positions()
        target = {s: GROSS * eq / len(basket) for s, _ in basket}
        # Sell names leaving the basket first, then top up the rest.
        for symbol, qty in sorted(held.items()):
            if symbol not in target:
                self.order(symbol, "sell" if qty > 0 else "buy", qty)
        prices = dict(basket)
        for symbol, want_usd in target.items():
            have_usd = held.get(symbol, 0.0) * prices[symbol]
            delta = want_usd - have_usd
            if abs(delta) < 0.02 * eq:  # skip dust-sized rebalances
                continue
            self.order(symbol, "buy" if delta > 0 else "sell",
                       delta / prices[symbol])
        self.state["entered_for"] = for_day
        self.state["ref_equity"] = eq
        self.save()
        print(f"entered basket for {for_day}: "
              f"{[s for s, _ in basket]} equity={eq:.2f}", flush=True)
        return True

    def tick(self):
        now = datetime.now(ET)
        today = now.date().isoformat()
        if today not in SESSIONS:
            return
        close_h, close_m = SESSIONS[today]
        close = now.replace(hour=close_h, minute=close_m, second=0,
                            microsecond=0)
        rotate_at = close - timedelta(minutes=10)
        open_at = now.replace(hour=9, minute=31, second=0, microsecond=0)
        if now < open_at or now > close + timedelta(minutes=5):
            return
        eq = equity()
        held = positions()
        print(f"{now.isoformat()} equity={eq:.2f} "
              f"positions={sorted(held)} ref={self.state['ref_equity']}",
              flush=True)
        # Near the close: rotate into tomorrow's basket, or finish.
        if now >= rotate_at and self.state["rotated_on"] != today:
            self.state["rotated_on"] = today
            self.save()
            if today == FINAL_DAY:
                self.flatten("final session")
            else:
                nxt = min(d for d in SESSIONS if d > today)
                self.enter_basket(nxt)
            return
        # First tick of a session with no basket: enter for today.
        if not held and self.state["entered_for"] != today \
                and self.state["flat_today"] != today:
            self.enter_basket(today)
            return
        # Daily truncation versus the reference equity.
        ref = self.state["ref_equity"]
        if held and ref:
            move = eq / ref - 1.0
            if move <= STOP or move >= LOCK:
                self.flatten(f"day move {move:+.4%}")
                self.state["flat_today"] = today
                self.state["entered_for"] = None
                self.save()


def main():
    bot = Bot()
    while True:
        try:
            bot.tick()
        except Exception as exc:
            print(f"tick error {exc}", flush=True)
        now = datetime.now(timezone.utc)
        if now > datetime(2026, 12, 30, 22, 30, tzinfo=timezone.utc):
            print("race window over, exiting", flush=True)
            return
        time.sleep(45)


if __name__ == "__main__":
    main()
