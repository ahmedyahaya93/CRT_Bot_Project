import hmac
import hashlib
import time
import json
import csv
import os
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime
from decimal import Decimal, ROUND_DOWN

API_KEY = "vJdtLFu4OeuvyyFOARSked1rxjNfHZdTysjexf6CFXugbiodru46o1kJH0mTjA91"
API_SECRET = "qyUnEcMTHrDOHqZ18XXJWpth4zwRqyr4H4fFaOdwwuP9Q2MUSdI1nMd2u16rsdIq"
BASE_URL = "https://testnet.binance.vision"

SYMBOL = "BTCUSDT"
INTERVAL = "15m"
CANDLES = 60
RISK_PCT = 1.0
MIN_RR = 2.0
SL_OFFSET = 0.1
MAX_TRADES = 2
SCAN_EVERY = 60


def ts():
    return datetime.now().strftime("%H:%M:%S")


def log(msg, tag="INFO"):
    tags = {"INFO": "\033[0m", "OK": "\033[92m", "WARN": "\033[93m", "ERR": "\033[91m", "TRADE": "\033[95m"}
    print(f"\033[90m{ts()}[0m {tags.get(tag, '\033[0m')}[{tag}]\033[0m {msg}")


def sign(secret, data):
    return hmac.new(secret.encode('utf-8'), data.encode('utf-8'), hashlib.sha256).hexdigest()


def public_get(path, params=None):
    params = params or {}
    qs = urllib.parse.urlencode(params)
    url = f"{BASE_URL}{path}{'?' + qs if qs else ''}"
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read())


def private_request(method, path, params=None):
    params = params or {}
    params["timestamp"] = int(time.time() * 1000)
    params["recvWindow"] = 60000
    qs = urllib.parse.urlencode(params)
    signed = dict(params)
    signed["signature"] = sign(API_SECRET, qs)
    qs_signed = urllib.parse.urlencode(signed)

    if method == "GET":
        req = urllib.request.Request(f"{BASE_URL}{path}?{qs_signed}", headers={"X-MBX-APIKEY": API_KEY}, method="GET")
    else:
        req = urllib.request.Request(BASE_URL + path, data=qs_signed.encode(), headers={"X-MBX-APIKEY": API_KEY, "Content-Type": "application/x-www-form-urlencoded"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            parsed = json.loads(body)
            raise Exception(f"Code {parsed.get('code')}: {parsed.get('msg')}")
        except json.JSONDecodeError:
            raise Exception(body.decode())


def fetch_candles():
    raw = public_get("/api/v3/klines", {"symbol": SYMBOL, "interval": INTERVAL, "limit": CANDLES})
    return [{"t": int(k[0]), "o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4]), "v": float(k[5])} for k in raw]


def scan_crt(candles):
    setups = []
    for i in range(1, len(candles) - 1):
        prev, curr = candles[i - 1], candles[i]
        bsl = curr["h"] > prev["h"] and curr["c"] < prev["h"]
        ssl = curr["l"] < prev["l"] and curr["c"] > prev["l"]
        if bsl or ssl:
            setups.append({"i": i, "type": "BSL" if bsl else "SSL", "candle": curr, "prev": prev})
    return setups


open_positions = []
last_sweep_id = ""
orders_sent = 0
realised_pnl = 0.0


def place_stop_limit(setup, balance, current_price):
    global orders_sent
    sweep_type = setup["type"]
    candle = setup["candle"]
    prev = setup["prev"]
    is_bull = sweep_type == "SSL"
    prev_range = prev["h"] - prev["l"] or 0.001
    entry = prev["l"] if is_bull else prev["h"]
    sl = candle["l"] - prev_range * 0.1 if is_bull else candle["h"] + prev_range * 0.1
    sl_dist = abs(entry - sl)
    tp = entry + sl_dist * MIN_RR if is_bull else entry - sl_dist * MIN_RR
    # Place stop price beyond current price so it doesn't trigger immediately
    stop_price = round(sl * 1.005 if is_bull else sl * 0.995, 1)
    limit_price = round(sl * 1.003 if is_bull else sl * 0.997, 1)
    entry_r = round(entry, 1)
    sl_r = round(sl, 1)
    tp_r = round(tp, 1)

    risk_usdt = balance * (RISK_PCT / 100)
    sl_dist_pct = abs((entry - sl) / entry) if entry else 0.01

    # Skip setup if SL is wider than 5% — too risky
    if sl_dist_pct > 0.05:
        log(f"Setup skipped — SL too wide ({sl_dist_pct * 100:.1f}%) | Max allowed: 5%", "WARN")
        return

    # Skip if SL is too tight (less than 0.15%) — causes oversized positions
    if sl_dist_pct < 0.0015:
        log(f"Setup skipped — SL too tight ({sl_dist_pct * 100:.2f}%) | Min allowed: 0.15%", "WARN")
        return

    position_usdt = risk_usdt / float(sl_dist_pct) if sl_dist_pct > 0 else risk_usdt
    position_usdt = min(position_usdt, balance * 0.95)  # Never use more than 95% of balance
    desired_qty = position_usdt / float(entry)
    qty = Decimal(str(desired_qty)).quantize(Decimal('0.00001'), rounding=ROUND_DOWN)
    side = "BUY" if is_bull else "SELL"
    price_tick = Decimal('0.01')
    stop_tick = Decimal('0.01')
    limit_price_q = Decimal(str(limit_price)).quantize(price_tick, rounding=ROUND_DOWN)
    stop_price_q = Decimal(str(stop_price)).quantize(stop_tick, rounding=ROUND_DOWN)

    log(f"Setup: {sweep_type} sweep → {side} | Entry ~{entry:.1f} | SL {sl:.1f} | TP {tp:.1f} | Qty {qty} | Stop {stop_price:.1f} | Limit {limit_price:.1f} | Current ~{current_price:.1f}", "TRADE")
    try:
        # BUY setups: entry is below current price → use LIMIT order
        # SELL setups: entry is above current price → use STOP_LOSS_LIMIT
        if side == "BUY":
            order = private_request(
                "POST",
                "/api/v3/order",
                {
                    "symbol": SYMBOL,
                    "side": side,
                    "type": "LIMIT",
                    "timeInForce": "GTC",
                    "quantity": f"{qty:.5f}",
                    "price": f"{round(entry, 1):.1f}",
                },
            )
        else:
            order = private_request(
                "POST",
                "/api/v3/order",
                {
                    "symbol": SYMBOL,
                    "side": side,
                    "type": "LIMIT",
                    "timeInForce": "GTC",
                    "quantity": f"{qty:.5f}",
                    "price": f"{round(entry, 1):.1f}",
                },
            )
        orders_sent += 1
        open_positions.append({"id": order["orderId"], "side": side, "entry": entry, "sl": sl, "tp": tp, "qty": qty, "type": sweep_type, "status": "open"})
        log(f"Order placed ✓ ID:{order['orderId']} Status:{order['status']}", "OK")
    except Exception as e:
        log(f"Order failed: {e}", "ERR")


def monitor_positions(price):
    global realised_pnl
    for p in open_positions:
        if p["status"] != "open":
            continue
        is_bull = p["side"] == "BUY"
        pnl = (float(price) - float(p["entry"])) * float(p["qty"]) if is_bull else (float(p["entry"]) - float(price)) * float(p["qty"])
        if is_bull:
            if price <= p["sl"]:
                p["status"] = "sl_hit"
                realised_pnl += pnl
                log(f"SL hit | P&L ${pnl:.2f}", "ERR")
            elif price >= p["tp"]:
                p["status"] = "tp_hit"
                realised_pnl += pnl
                log(f"TP hit ✓ | P&L +${pnl:.2f}", "OK")
        else:
            if price >= p["sl"]:
                p["status"] = "sl_hit"
                realised_pnl += pnl
                log(f"SL hit | P&L ${pnl:.2f}", "ERR")
            elif price <= p["tp"]:
                p["status"] = "tp_hit"
                realised_pnl += pnl
                log(f"TP hit ✓ | P&L +${pnl:.2f}", "OK")


def main():
    global last_sweep_id
    log("Checking connection to Binance Testnet…")
    try:
        public_get("/api/v3/ping")
        log("Connected to Binance Testnet ✓", "OK")
    except Exception as e:
        log(f"Cannot reach testnet: {e}", "ERR")
        return

    try:
        balance = private_request("GET", "/api/v3/account")
        usdt = next((b for b in balance["balances"] if b["asset"] == "USDT"), None)
        bal = float(usdt["free"]) if usdt else 0.0
        log(f"Balance: {bal:.2f} USDT", "OK")
    except Exception as e:
        log(f"Balance error: {e}", "ERR")
        return

    # Show any existing open orders on startup
    try:
        orders = private_request("GET", "/api/v3/openOrders", {"symbol": SYMBOL})
        if orders:
            log(f"Open orders on Binance: {len(orders)}", "OK")
            for o in orders:
                log(f"  ID:{o['orderId']} | {o['side']} | Qty:{o['origQty']} | Price:{o['price']} | Status:{o['status']}", "INFO")
            # Cancel all stale open orders from previous sessions
            private_request("DELETE", "/api/v3/openOrders", {"symbol": SYMBOL})
            log("Stale orders from previous session cancelled ✓", "WARN")
        else:
            log("No open orders on Binance right now", "INFO")
    except Exception as e:
        log(f"Could not fetch open orders: {e}", "ERR")

    log("Starting CRT scanner…")
    while True:
        try:
            candles = fetch_candles()
            price = candles[-1]["c"]
            setups = scan_crt(candles)
            open_count = len([p for p in open_positions if p["status"] == "open"])
            log(f"{SYMBOL} ${price:,.2f} | {len(setups)} CRT zone(s) | {open_count} open trade(s) | P&L ${realised_pnl:.2f}")
            monitor_positions(price)
            if setups:
                latest = setups[-1]
                sweep_id = f"{latest['candle']['t']}-{latest['type']}"
                if sweep_id != last_sweep_id:
                    last_sweep_id = sweep_id
                    if open_count < MAX_TRADES:
                        acc = private_request("GET", "/api/v3/account")
                        usdt = next((b for b in acc["balances"] if b["asset"] == "USDT"), None)
                        balance = float(usdt["free"]) if usdt else 0.0
                        place_stop_limit(latest, balance, price)
                    else:
                        log(f"Max trades ({MAX_TRADES}) reached — skipping setup", "WARN")
        except KeyboardInterrupt:
            log("Bot stopped by user.", "WARN")
            break
        except Exception as e:
            log(f"Scan error: {e}", "ERR")
        time.sleep(SCAN_EVERY)


if __name__ == "__main__":
    main()
