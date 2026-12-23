"""Cakra Week Compass - live US equities bot for predicted.gg.

Strategy (parameters replanted 23 Dec 2026 from the two resolved
predicted.gg editions on make.fun plus field/sizing simulation):
  * Pick the 4 names with the weakest trailing 20-session return from
    a 15-name large-cap universe (20-day reversal beat momentum and
    long/short variants on weekly MPPM(gamma=10) in backtests).
  * Hold them overnight at 180% gross (45% each).  The resolved
    fields showed our earlier 120% gross / 6-name shape was sized
    far below the paid-zone cutoff: MPPM(gamma=10) pays consistent
    per-split profit at size, and a small low-variance book cannot
    reach the cutoff even when it is profitable.
  * Venue cap: an order that opens/adds to a position is at most
    25% of equity (size_cap), and market orders are also worked
    against a volume cap with the remainder cancelled.  Buys are
    therefore sliced to at most 24% of equity per order, filled_qty
    is read from every reply, partial fills are retried (max 3
    retries per name), and a periodic top-up completes any basket
    left under-filled.  Reducing/closing orders are not size-capped
    by the venue, so flatten sells go as single orders.
  * Daily risk truncation versus the entry reference equity:
    flatten at -0.40% (stop, highest priority - gamma=10 punishes
    a negative split far more than it rewards a big one).  The old
    +0.75% flatten lock cut off exactly the right tail the paid
    zone is made of, so it is now a trailing lock: once the session
    move reaches +0.75% the trail arms, and the book flattens if
    the move falls 0.35 points from its session peak, or at once
    at +2.0% (hard lock).  Peak move is persisted in state and
    reset every session / new entry.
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
PICKS = 4
GROSS = 1.80
STOP = -0.0040
ARM = 0.0075        # trailing lock arms at +0.75% session move
TRAIL = 0.0035      # flatten 0.35 points below the session peak move
HARD_LOCK = 0.020   # flatten immediately at +2.0% session move
SLICE_CAP = 0.24    # max buy/add slice, fraction of equity (< 25% cap)
MAX_RETRIES = 3     # partial-fill retries per name
RETRY_SLEEP = 3     # seconds between partial-fill retries
TOPUP_GAP = 600     # seconds between basket top-up attempts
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
                 "Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0"})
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


CLOSES_CACHE = Path(os.environ.get(
    "CLOSES_CACHE",
    str(Path(__file__).resolve().parent.parent / "work" / "closes-cache.json")))


def daily_closes(symbol):
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           f"{symbol}?range=3mo&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            result = json.loads(resp.read().decode())["chart"]["result"][0]
        return [c for c in result["indicators"]["quote"][0]["close"] if c]
    except Exception:
        # Egress from the service may not reach Yahoo; fall back to the
        # closes cache refreshed from the agent shell (work/refresh-closes.py).
        cache = json.loads(CLOSES_CACHE.read_text())
        return cache["closes"][symbol]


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
                      "rotated_on": None, "peak_move": None,
                      "peak_day": None, "last_topup": None,
                      "basket": [], "basket_prices": {}}
        if STATE_PATH.exists():
            try:
                self.state.update(json.loads(STATE_PATH.read_text()))
            except Exception:
                pass

    def save(self):
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(self.state))

    def order(self, symbol, side, qty):
        """Place one market order; return filled_qty (None if unknown)."""
        self.state["counter"] += 1
        tag = f"mf1.{COMMIT8}.{self.state['counter']}"
        payload = {"client_order_id": tag, "symbol": symbol,
                   "asset_class": "stock", "side": side,
                   "type": "market", "qty": f"{abs(qty):.9f}",
                   "time_in_force": "day"}
        filled = None
        try:
            reply = api("/v1/orders", payload)
            order = reply.get("order", {})
            if order.get("filled_qty") is not None:
                filled = float(order["filled_qty"])
            print(f"order {tag} {side} {symbol} qty={abs(qty):.6f} "
                  f"status={order.get('status')} "
                  f"filled={order.get('filled_qty')}", flush=True)
            # Fills are async: an accepted order with filled_qty=0 is
            # NOT a partial fill.  Poll it to a terminal state before
            # anyone retries the remainder, or retries duplicate it.
            oid = order.get("id") or order.get("order_id")
            status = str(order.get("status") or "").lower()
            deadline = time.time() + 15
            while (oid and filled is not None and filled < abs(qty) * 0.999
                   and status not in ("filled", "cancelled", "canceled",
                                      "rejected", "expired")
                   and time.time() < deadline):
                time.sleep(2)
                try:
                    got = api(f"/v1/orders/{oid}")
                    order = got.get("order", got)
                    status = str(order.get("status") or "").lower()
                    if order.get("filled_qty") is not None:
                        filled = float(order["filled_qty"])
                except Exception:
                    break
            if filled is not None and filled < abs(qty) * 0.999 and \
                    status not in ("cancelled", "canceled", "rejected",
                                   "expired", "partially_filled"):
                # Still working: count the slice as pending-filled so
                # no duplicate order is placed for the same slice.
                print(f"order {tag} still {status or 'open'} "
                      f"filled={filled}, counting slice as pending",
                      flush=True)
                filled = abs(qty)
        except Exception as exc:
            print(f"order {tag} {side} {symbol} FAILED {exc}", flush=True)
        self.save()
        return filled

    def order_usd(self, symbol, side, usd, price, eq):
        """Buy/add `usd` of `symbol`, sliced under the venue size cap.

        Each slice is at most SLICE_CAP of equity.  filled_qty is
        read from every reply; a partial fill (volume_cap) retries
        the remainder after a short pause, at most MAX_RETRIES
        retries for this name, then stops and leaves the rest to
        the periodic top-up.  Returns the USD amount filled.
        """
        if price <= 0 or usd <= 0 or eq <= 0:
            return 0.0
        remaining = float(usd)
        filled_usd = 0.0
        retries = 0
        while remaining > 1.0:
            slice_usd = min(remaining, SLICE_CAP * eq)
            filled_qty = self.order(symbol, side, slice_usd / price)
            if filled_qty is None:
                # Reply unknown: do not risk a duplicate add.
                print(f"order_usd {symbol} unknown fill, stopping",
                      flush=True)
                break
            got = filled_qty * price
            filled_usd += got
            remaining -= got
            if got >= 0.999 * slice_usd:
                continue  # slice done; next slice if any remains
            # Partial fill (e.g. volume_cap remainder cancelled).
            if retries >= MAX_RETRIES:
                print(f"order_usd {symbol} partial, retries exhausted, "
                      f"remaining=${remaining:.2f} left to top-up",
                      flush=True)
                break
            retries += 1
            print(f"order_usd {symbol} partial filled=${got:.2f} of "
                  f"${slice_usd:.2f}, retry {retries}/{MAX_RETRIES} "
                  f"remaining=${remaining:.2f}", flush=True)
            time.sleep(RETRY_SLEEP)
        return filled_usd

    def flatten(self, reason):
        held = positions()
        for symbol, qty in sorted(held.items()):
            # Reducing orders are not size-capped: single order each.
            self.order(symbol, "sell" if qty > 0 else "buy", qty)
        print(f"flattened ({reason}) names={len(held)}", flush=True)

    def _basket_prices(self, symbols):
        """Latest prices for stored basket names, feed permitting."""
        prices = dict(self.state.get("basket_prices") or {})
        for symbol in symbols:
            try:
                closes = daily_closes(symbol)
                if closes:
                    prices[symbol] = closes[-1]
            except Exception as exc:
                print(f"feed {symbol} error {exc}", flush=True)
        return prices

    def enter_basket(self, for_day):
        # A top-up for the same day reuses the stored basket and
        # keeps the reference equity / peak: it only completes the
        # delta, it is not a new entry.
        topup = (self.state["entered_for"] == for_day
                 and bool(self.state.get("basket")))
        if topup:
            prices = self._basket_prices(self.state["basket"])
            basket = [(s, prices[s]) for s in self.state["basket"]
                      if prices.get(s)]
        else:
            basket = choose_basket()
        if len(basket) < 3:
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
            if delta > 0:
                self.order_usd(symbol, "buy", delta, prices[symbol], eq)
            else:
                self.order(symbol, "sell", delta / prices[symbol])
        if not topup:
            self.state["ref_equity"] = eq
            self.state["peak_move"] = None
            self.state["peak_day"] = None
            self.state["basket"] = [s for s, _ in basket]
        self.state["basket_prices"] = prices
        self.state["entered_for"] = for_day
        self.save()
        print(f"entered basket for {for_day}: "
              f"{[s for s, _ in basket]} equity={eq:.2f} "
              f"topup={topup}", flush=True)
        return True

    def truncation_check(self, today, eq, held):
        """Stop / hard lock / trailing lock.  True if flattened."""
        ref = self.state["ref_equity"]
        if not held or not ref:
            return False
        move = eq / ref - 1.0
        if self.state.get("peak_day") != today:
            self.state["peak_day"] = today
            self.state["peak_move"] = move
        elif self.state.get("peak_move") is None \
                or move > self.state["peak_move"]:
            self.state["peak_move"] = move
        peak = self.state["peak_move"]
        reason = None
        if move <= STOP:
            reason = f"stop day move {move:+.4%}"
        elif move >= HARD_LOCK:
            reason = f"hard lock day move {move:+.4%}"
        elif peak >= ARM and move <= peak - TRAIL:
            reason = (f"trailing lock peak {peak:+.4%} "
                      f"move {move:+.4%}")
        if reason is None:
            self.save()
            return False
        self.flatten(reason)
        self.state["flat_today"] = today
        self.state["entered_for"] = None
        self.state["peak_move"] = None
        self.state["peak_day"] = None
        self.save()
        return True

    def gross_ratio(self, held, eq):
        """Filled gross / equity from last known basket prices."""
        if eq <= 0:
            return None
        prices = self.state.get("basket_prices") or {}
        total = 0.0
        for symbol, qty in held.items():
            price = prices.get(symbol)
            if not price:
                try:
                    closes = daily_closes(symbol)
                    price = closes[-1] if closes else None
                except Exception:
                    price = None
            if not price:
                return None
            total += abs(qty) * price
        return total / eq

    def maybe_topup(self, today, now, rotate_at, eq, held):
        """Complete an under-filled basket, at most once per 10 min."""
        if not held or self.state["entered_for"] != today:
            return
        if self.state["flat_today"] == today:
            return
        if now >= rotate_at - timedelta(minutes=15):
            return
        last = self.state.get("last_topup")
        if last and time.time() - last < TOPUP_GAP:
            return
        ratio = self.gross_ratio(held, eq)
        basket = self.state.get("basket") or []
        missing = [s for s in basket if s not in held]
        if ratio is None:
            return
        if 0.90 * GROSS <= ratio <= 1.10 * GROSS and not missing:
            return
        print(f"rebalance: filled gross {ratio:.3f} vs target "
              f"{GROSS:.3f}, missing={missing}", flush=True)
        self.state["last_topup"] = time.time()
        self.save()
        self.enter_basket(today)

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
        # Daily stop / trailing lock versus the reference equity.
        if self.truncation_check(today, eq, held):
            return
        # Complete a basket left under-filled by partial fills.
        self.maybe_topup(today, now, rotate_at, eq, held)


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
