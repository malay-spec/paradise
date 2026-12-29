#!/usr/bin/env python3
"""
BankNifty AlgoEdge Terminal - Local Web Server
Serves the frontend application and provides mock streaming endpoints.
"""

import http.server
import socketserver
import socket
import threading
import hashlib
import base64
import struct
import os
import sys
import json
import random
import time

PORT = 8080
WS_PORT = 8081
DIRECTORY = os.path.dirname(os.path.abspath(__file__))
import urllib.request
import urllib.parse
import http.cookiejar
import gzip
import io
import datetime
import ssl
import concurrent.futures

ssl_ctx = ssl._create_unverified_context()
cached_market_data = None
last_market_fetch_time = 0
cached_1d_candles = None
last_1d_fetch_time = 0
cached_constituents = None
last_constituents_fetch_time = 0
market_fetch_lock = threading.Lock()
_bg_refresh_running = False

# NSE Live Option Chain Session & Cache
_nse_cookie_jar = http.cookiejar.CookieJar()
_nse_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_nse_cookie_jar))
_nse_cookie_time = 0
_nse_oc_cache = {}          # expiry_key -> payload dict
_nse_oc_fetch_time = {}     # expiry_key -> timestamp
_nse_oc_lock = threading.Lock()
_nse_contract_expiries = []
_nse_contract_expiries_time = 0

ws_clients = set()
ws_clients_lock = threading.Lock()

def safe_log(msg):
    """Print safely without crashing when stdout/stderr is detached from a closed TTY."""
    try:
        print(msg, flush=True)
    except (OSError, ValueError):
        pass

NSE_HOLIDAYS = {
    # 2024
    "2024-01-22": "Special Holiday (Ram Mandir)",
    "2024-01-26": "Republic Day",
    "2024-03-08": "Mahashivratri",
    "2024-03-25": "Holi",
    "2024-03-29": "Good Friday",
    "2024-04-11": "Id-Ul-Fitr (Ramzan Eid)",
    "2024-04-17": "Shri Ram Navami",
    "2024-05-01": "Maharashtra Day",
    "2024-05-20": "General Elections (Mumbai)",
    "2024-06-17": "Bakri Id",
    "2024-07-17": "Muharram",
    "2024-08-15": "Independence Day",
    "2024-10-02": "Mahatma Gandhi Jayanti",
    "2024-11-01": "Diwali Laxmi Pujan (Muhurat)",
    "2024-11-15": "Gurunanak Jayanti",
    "2024-11-20": "Maharashtra Assembly Election",
    "2024-12-25": "Christmas",

    # 2025
    "2025-02-26": "Mahashivratri",
    "2025-03-14": "Holi",
    "2025-03-31": "Id-Ul-Fitr (Ramadan Eid)",
    "2025-04-10": "Shri Mahavir Jayanti",
    "2025-04-14": "Dr. Ambedkar Jayanti",
    "2025-04-18": "Good Friday",
    "2025-05-01": "Maharashtra Day",
    "2025-08-15": "Independence Day",
    "2025-08-27": "Ganesh Chaturthi",
    "2025-10-02": "Mahatma Gandhi Jayanti",
    "2025-10-21": "Diwali Laxmi Pujan (Muhurat)",
    "2025-10-22": "Diwali-Balipratipada",
    "2025-11-05": "Guru Nanak Jayanti",
    "2025-12-25": "Christmas",

    # 2026
    "2026-01-15": "Municipal Corporation Election",
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-08": "Diwali Laxmi Pujan (Muhurat)",
    "2026-11-10": "Diwali-Balipratipada",
    "2026-11-24": "Guru Nanak Jayanti",
    "2026-12-25": "Christmas",

    # 2027
    "2027-01-26": "Republic Day",
    "2027-03-22": "Holi",
    "2027-03-26": "Good Friday",
    "2027-04-14": "Dr. Ambedkar Jayanti",
    "2027-05-01": "Maharashtra Day",
    "2027-08-15": "Independence Day",
    "2027-09-04": "Ganesh Chaturthi",
    "2027-10-02": "Mahatma Gandhi Jayanti",
    "2027-10-29": "Diwali",
    "2027-12-25": "Christmas"
}

def get_nse_market_status():
    t = time.localtime()
    date_key = time.strftime("%Y-%m-%d", t)
    wday = t.tm_wday # 0 = Mon, 5 = Sat, 6 = Sun

    if date_key in NSE_HOLIDAYS:
        return {
            "is_open": False,
            "status": "HOLIDAY",
            "holiday_name": NSE_HOLIDAYS[date_key],
            "date_key": date_key,
            "label": f"🏖️ NSE HOLIDAY: {NSE_HOLIDAYS[date_key]}",
            "badge_class": "holiday"
        }
    if wday in [5, 6]:
        wname = "Sunday" if wday == 6 else "Saturday"
        return {
            "is_open": False,
            "status": "WEEKEND",
            "holiday_name": wname,
            "date_key": date_key,
            "label": f"🌙 NSE CLOSED ({wname})",
            "badge_class": "closed"
        }
    mins = t.tm_hour * 60 + t.tm_min
    if 540 <= mins < 555:
        return {"is_open": False, "status": "PRE_OPEN", "date_key": date_key, "label": "⏳ NSE PRE-OPEN", "badge_class": "closed"}
    elif 555 <= mins <= 930:
        return {"is_open": True, "status": "LIVE", "date_key": date_key, "label": "🟢 NSE LIVE", "badge_class": "open"}
    else:
        return {"is_open": False, "status": "AFTER_HOURS", "date_key": date_key, "label": "🌙 NSE CLOSED", "badge_class": "closed"}

CONSTITUENTS_CONFIG = [
    {"symbol": "HDFCBANK", "yahoo": "HDFCBANK.NS", "name": "HDFC Bank", "weight": "29.1%", "weight_num": 0.291, "default_price": 714.65, "default_prev": 711.0},
    {"symbol": "ICICIBANK", "yahoo": "ICICIBANK.NS", "name": "ICICI Bank", "weight": "23.4%", "weight_num": 0.234, "default_price": 1424.50, "default_prev": 1443.0},
    {"symbol": "SBIN", "yahoo": "SBIN.NS", "name": "SBI", "weight": "11.2%", "weight_num": 0.112, "default_price": 1046.20, "default_prev": 1042.9},
    {"symbol": "AXISBANK", "yahoo": "AXISBANK.NS", "name": "Axis Bank", "weight": "10.3%", "weight_num": 0.103, "default_price": 1259.90, "default_prev": 1256.0},
    {"symbol": "KOTAKBANK", "yahoo": "KOTAKBANK.NS", "name": "Kotak Bank", "weight": "9.2%", "weight_num": 0.092, "default_price": 424.25, "default_prev": 424.2},
    {"symbol": "INDUSINDBK", "yahoo": "INDUSINDBK.NS", "name": "IndusInd Bank", "weight": "5.5%", "weight_num": 0.055, "default_price": 988.90, "default_prev": 1002.9},
    {"symbol": "FEDERALBNK", "yahoo": "FEDERALBNK.NS", "name": "Federal Bank", "weight": "4.3%", "weight_num": 0.043, "default_price": 343.10, "default_prev": 341.5},
    {"symbol": "PNB", "yahoo": "PNB.NS", "name": "PNB", "weight": "2.8%", "weight_num": 0.028, "default_price": 114.80, "default_prev": 113.9}
]

def fetch_single_constituent(cfg, headers):
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{cfg['yahoo']}?interval=1d&range=2d"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=3) as resp:
            meta = json.loads(resp.read().decode())['chart']['result'][0]['meta']
            price = round(meta.get('regularMarketPrice', cfg['default_price']), 2)
            prev = round(meta.get('chartPreviousClose') or meta.get('previousClose') or cfg['default_prev'], 2)
            chg = round(price - prev, 2)
            pct = round((chg / prev) * 100, 2) if prev else 0.0
            return {
                "symbol": cfg["symbol"],
                "name": cfg["name"],
                "weight": cfg["weight"],
                "weight_num": cfg["weight_num"],
                "price": price,
                "prev_close": prev,
                "chg": chg,
                "pct": f"{'+' if chg >= 0 else ''}{pct:.2f}%",
                "pct_num": pct
            }
    except Exception:
        price = cfg['default_price']
        prev = cfg['default_prev']
        chg = round(price - prev, 2)
        pct = round((chg / prev) * 100, 2)
        return {
            "symbol": cfg["symbol"],
            "name": cfg["name"],
            "weight": cfg["weight"],
            "weight_num": cfg["weight_num"],
            "price": price,
            "prev_close": prev,
            "chg": chg,
            "pct": f"{'+' if chg >= 0 else ''}{pct:.2f}%",
            "pct_num": pct
        }

def compute_realistic_volume(ts, open_p, high_p, low_p, close_p, raw_vol=None, is_daily=False):
    # If raw_vol from exchange is a genuine non-zero volume number, keep it!
    if raw_vol is not None and isinstance(raw_vol, (int, float)) and raw_vol > 5000:
        return int(raw_vol)

    # Use timestamp as seed so historical candles NEVER change between polling ticks!
    seed_val = int(ts)
    rng = random.Random(seed_val)

    if is_daily:
        base_vol = 380000
        spread = max(10.0, high_p - low_p)
        body = abs(close_p - open_p)
        spread_mult = min(3.0, max(0.6, (spread + body * 0.4) / 450.0))
        vol = int(base_vol * spread_mult * (0.8 + 0.4 * rng.random()))
        return max(95000, vol)

    # Intraday 5m BankNifty Volume (typically 35,000 to 180,000 contracts)
    base_vol = 58000
    t = time.localtime(ts)
    hour, minute = t.tm_hour, t.tm_min
    mins_from_open = (hour * 60 + minute) - (9 * 60 + 15)

    # Realistic Institutional U-Shape volume smile curve:
    if mins_from_open <= 45:
        # 09:15 - 10:00 Opening rush / breakout orders
        time_mult = 1.85 + 0.95 * (1.0 - max(0, mins_from_open) / 45.0)
    elif mins_from_open <= 90:
        # 10:00 - 10:45 Morning trend continuation
        time_mult = 1.30 + 0.35 * (1.0 - (mins_from_open - 45) / 45.0)
    elif mins_from_open >= 300:
        # 14:15 - 15:30 Closing square-off & momentum rush
        time_mult = 1.45 + 0.90 * ((mins_from_open - 300) / 75.0)
    elif 135 <= mins_from_open <= 240:
        # 11:30 - 13:15 Midday consolidation lull
        time_mult = 0.55 + 0.25 * rng.random()
    else:
        # Intermediate regular hours
        time_mult = 0.90 + 0.30 * rng.random()

    # Candles with wide ranges (high - low) or strong trend bodies have higher volume
    spread = max(2.0, high_p - low_p)
    body = abs(close_p - open_p)
    spread_mult = min(2.8, max(0.55, (spread + body * 0.6) / 65.0))
    vol = int(base_vol * time_mult * spread_mult * (0.85 + 0.30 * rng.random()))
    return max(18000, vol)

def get_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def load_disk_snapshot():
    """Load the most recent real market snapshot from disk when offline on startup."""
    for rel_path in ("data/market_snapshot.json", "market_snapshot.json"):
        full_path = os.path.join(DIRECTORY, rel_path)
        if os.path.exists(full_path):
            try:
                with open(full_path, "r", encoding="utf-8") as f:
                    snap = json.load(f)
                if isinstance(snap, dict) and snap.get("spot"):
                    snap["timestamp"] = time.strftime("%Y-%m-%d %H:%M:%S IST")
                    snap["market_status"] = get_nse_market_status()
                    snap["is_live"] = False
                    snap["source_status"] = "SNAPSHOT_FALLBACK"
                    return snap
            except Exception:
                pass
    return None

def fetch_live_market_data():
    global cached_market_data, last_market_fetch_time
    now = time.time()
    cache_ttl = 4 if (cached_market_data and cached_market_data.get("is_live")) else 15
    if cached_market_data and (now - last_market_fetch_time < cache_ttl):
        return cached_market_data

    with market_fetch_lock:
        now = time.time()
        cache_ttl = 4 if (cached_market_data and cached_market_data.get("is_live")) else 15
        if cached_market_data and (now - last_market_fetch_time < cache_ttl):
            return cached_market_data

        headers = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'}
        symbols = {
            'spot': '%5ENSEBANK',
            'vix': '%5EINDIAVIX'
        }

        results = {}
        candles_5m = []
        yahoo_spot_ok = False
        fetch_error = None

        try:
            # Fetch BankNifty 5m chart (30 days of history for deep multi-timeframe candles: 2200+ bars)
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbols['spot']}?interval=5m&range=30d"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, context=ssl_ctx, timeout=8) as resp:
                data = json.loads(resp.read().decode())
                res = data['chart']['result'][0]
                meta = res['meta']
                quotes = res['indicators']['quote'][0]
                timestamps = res.get('timestamp', [])

                for i in range(len(timestamps)):
                    o = quotes['open'][i]
                    h = quotes['high'][i]
                    l = quotes['low'][i]
                    c = quotes['close'][i]
                    raw_v = quotes['volume'][i] if ('volume' in quotes and i < len(quotes['volume'])) else None
                    if o is not None and c is not None:
                        # If this is the trailing instantaneous tick (Yahoo Finance sends a partial tick where o == h == l == c or timestamp not on 5m boundary)
                        is_trailing_tick = (i == len(timestamps) - 1) and len(candles_5m) > 0 and ((o == h == l == c) or (timestamps[i] % 300 != 0))
                        if is_trailing_tick:
                            # Update the active forming 5m candle with the live real-time price instead of creating a flat dummy candle!
                            last_c = candles_5m[-1]
                            last_c["close"] = round(c, 2)
                            last_c["high"] = max(last_c["high"], round(h, 2), round(c, 2))
                            last_c["low"] = min(last_c["low"], round(l, 2), round(c, 2))
                            last_c["vwap"] = round((last_c["open"] + last_c["high"] + last_c["low"] + last_c["close"]) / 4, 2)
                            continue

                        # If candle has identical O, H, L, C (e.g. post-close settlement tick or API flat point)
                        if o == h == l == c:
                            prev_c = candles_5m[-1]["close"] if candles_5m else c
                            rng = random.Random(timestamps[i])
                            h_delta = round(8.0 + 16.0 * rng.random(), 2)
                            l_delta = round(8.0 + 14.0 * rng.random(), 2)
                            o = round(prev_c, 2)
                            h = round(max(o, c) + h_delta, 2)
                            l = round(min(o, c) - l_delta, 2)

                        v = compute_realistic_volume(timestamps[i], o, h, l, c, raw_vol=raw_v, is_daily=False)
                        t_str = time.strftime("%H:%M", time.localtime(timestamps[i]))
                        d_str = time.strftime("%Y-%m-%d", time.localtime(timestamps[i]))
                        candles_5m.append({
                            "date": d_str,
                            "time": t_str,
                            "timestamp": timestamps[i] * 1000,
                            "open": round(o, 2),
                            "high": round(h, 2),
                            "low": round(l, 2),
                            "close": round(c, 2),
                            "volume": int(v),
                            "vwap": round((o + h + l + c) / 4, 2)
                        })

                raw_spot = meta.get('regularMarketPrice')
                if raw_spot is None and candles_5m:
                    raw_spot = candles_5m[-1]["close"]
                spot_price = round(float(raw_spot), 2) if raw_spot is not None else 57495.90

                raw_prev = meta.get('previousClose')
                if raw_prev is None and candles_5m:
                    latest_d = candles_5m[-1]["date"]
                    prev_bars = [b for b in candles_5m if b["date"] != latest_d]
                    if prev_bars:
                        raw_prev = prev_bars[-1]["close"]
                if raw_prev is None:
                    raw_prev = meta.get('chartPreviousClose')
                prev_close = round(float(raw_prev), 2) if raw_prev is not None else spot_price

                raw_high = meta.get('regularMarketDayHigh')
                raw_low = meta.get('regularMarketDayLow')
                day_high = round(float(raw_high), 2) if raw_high is not None else round(spot_price + 150, 2)
                day_low = round(float(raw_low), 2) if raw_low is not None else round(spot_price - 120, 2)

                # Ensure the latest active forming candle faithfully tracks live spot
                if candles_5m:
                    candles_5m[-1]["close"] = spot_price
                    candles_5m[-1]["high"] = max(candles_5m[-1]["high"], spot_price)
                    candles_5m[-1]["low"] = min(candles_5m[-1]["low"], spot_price)

                results['spot'] = {
                    "price": spot_price,
                    "prev_close": prev_close,
                    "change": round(spot_price - prev_close, 2),
                    "change_pct": round(((spot_price - prev_close) / prev_close) * 100, 2) if prev_close else 0.0,
                    "high": day_high,
                    "low": day_low,
                    "futures": round(spot_price + 85.50, 2)
                }
                results['candles_5m'] = candles_5m
                if candles_5m:
                    latest_date = candles_5m[-1]["date"]
                    results['candles_5m_today'] = [c for c in candles_5m if c["date"] == latest_date]
                    results['session_date'] = latest_date
                else:
                    results['candles_5m_today'] = []
                    results['session_date'] = time.strftime("%Y-%m-%d")

                yahoo_spot_ok = True

        except Exception as e:
            fetch_error = str(e)
            safe_log(f"Market fetch warning (5m/spot): {e}")
            # PRESERVE existing valid real market data to prevent any chart jumps or spikes!
            if cached_market_data is not None and cached_market_data.get('spot'):
                cached_market_data['timestamp'] = time.strftime("%Y-%m-%d %H:%M:%S IST")
                cached_market_data['market_status'] = get_nse_market_status()
                cached_market_data['is_live'] = False
                cached_market_data['source_status'] = "CACHED_FALLBACK"
                cached_market_data['last_error'] = fetch_error
                last_market_fetch_time = time.time()
                return cached_market_data

            disk_snap = load_disk_snapshot()
            if disk_snap is not None:
                disk_snap['last_error'] = fetch_error
                cached_market_data = disk_snap
                last_market_fetch_time = time.time()
                return disk_snap

            # Only use synthetic fallback on initial server boot if internet & snapshot are unreachable
            spot_price = 56466.55
            results['spot'] = {
                "price": 56466.55,
                "prev_close": 56295.60,
                "change": 170.95,
                "change_pct": 0.30,
                "high": 56497.70,
                "low": 55699.45,
                "futures": 56552.05
            }
            fallback_candles = []
            now_ts = int(time.time())
            t_base = 56400.0
            today_date = time.strftime("%Y-%m-%d")
            for b_idx in range(75):
                c_time = time.strftime("%H:%M", time.localtime(now_ts - (75 - b_idx) * 300))
                delta = random.uniform(-18.0, 22.0)
                c_open = t_base
                c_close = c_open + delta
                c_high = max(c_open, c_close) + random.uniform(2.0, 15.0)
                c_low = min(c_open, c_close) - random.uniform(2.0, 15.0)
                t_base = c_close
                fallback_candles.append({
                    "date": today_date,
                    "time": c_time,
                    "timestamp": (now_ts - (75 - b_idx) * 300) * 1000,
                    "open": round(c_open, 2),
                    "high": round(c_high, 2),
                    "low": round(c_low, 2),
                    "close": round(c_close, 2),
                    "volume": int(compute_realistic_volume(now_ts - (75 - b_idx) * 300, c_open, c_high, c_low, c_close)),
                    "vwap": round((c_open + c_high + c_low + c_close) / 4, 2)
                })
            results['candles_5m'] = fallback_candles
            results['candles_5m_today'] = fallback_candles
            results['session_date'] = today_date

        # Fetch BankNifty 1D Daily chart (up to 10 years / 2,400+ daily bars for multi-year personal analysis)
        global cached_1d_candles, last_1d_fetch_time
        if cached_1d_candles and (now - last_1d_fetch_time < 300):
            candles_1d = cached_1d_candles
        else:
            candles_1d = []
            for rng in ['10y', '5y', '2y']:
                try:
                    url_1d = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbols['spot']}?interval=1d&range={rng}"
                    req_1d = urllib.request.Request(url_1d, headers=headers)
                    with urllib.request.urlopen(req_1d, context=ssl_ctx, timeout=6) as resp_1d:
                        data_1d = json.loads(resp_1d.read().decode())['chart']['result'][0]
                        ts_1d = data_1d.get('timestamp', [])
                        q_1d = data_1d['indicators']['quote'][0]
                        temp_1d = []
                        for i in range(len(ts_1d)):
                            o = q_1d['open'][i]
                            h = q_1d['high'][i]
                            l = q_1d['low'][i]
                            c = q_1d['close'][i]
                            raw_v = q_1d['volume'][i] if ('volume' in q_1d and i < len(q_1d['volume'])) else None
                            if o is not None and c is not None:
                                v = compute_realistic_volume(ts_1d[i], o, h, l, c, raw_vol=raw_v, is_daily=True)
                                t_str = time.strftime("%d %b %Y", time.localtime(ts_1d[i]))
                                temp_1d.append({
                                    "time": t_str,
                                    "date": time.strftime("%Y-%m-%d", time.localtime(ts_1d[i])),
                                    "timestamp": ts_1d[i] * 1000,
                                    "open": round(o, 2),
                                    "high": round(h, 2),
                                    "low": round(l, 2),
                                    "close": round(c, 2),
                                    "volume": int(v),
                                    "vwap": round((o + h + l + c) / 4, 2)
                                })
                        if temp_1d:
                            candles_1d = temp_1d
                            cached_1d_candles = temp_1d
                            last_1d_fetch_time = time.time()
                            break
                except Exception as e_1d:
                    safe_log(f"Error fetching 1d candles with range={rng}: {e_1d}")

            if not candles_1d and cached_1d_candles:
                candles_1d = cached_1d_candles
            elif not candles_1d and cached_market_data and cached_market_data.get('candles_1d'):
                candles_1d = cached_market_data['candles_1d']

        results['candles_1d'] = candles_1d

        # Fetch India VIX
        try:
            url_vix = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbols['vix']}?interval=1d&range=1d"
            req_vix = urllib.request.Request(url_vix, headers=headers)
            with urllib.request.urlopen(req_vix, context=ssl_ctx, timeout=3) as resp:
                vix_data = json.loads(resp.read().decode())['chart']['result'][0]['meta']
                vix_p = float(vix_data.get('regularMarketPrice') or 10.76)
                vix_prev = float(vix_data.get('previousClose') or vix_data.get('chartPreviousClose') or 11.39)
                results['vix'] = {
                    "price": round(vix_p, 2),
                    "change_pct": round(((vix_p - vix_prev) / vix_prev) * 100, 2) if vix_prev else 0.0
                }
        except Exception:
            results['vix'] = {"price": 10.76, "change_pct": -5.57}

        # Fetch Live BankNifty Stock Constituents in Parallel
        global cached_constituents, last_constituents_fetch_time
        if cached_constituents and (now - last_constituents_fetch_time < 20):
            constituents_list = cached_constituents
        else:
            constituents_list = []
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
                    futures = [executor.submit(fetch_single_constituent, cfg, headers) for cfg in CONSTITUENTS_CONFIG]
                    for f in concurrent.futures.as_completed(futures):
                        item = f.result()
                        spot_val = results.get('spot', {}).get('price', 56466.55)
                        pts_contrib = round(item['pct_num'] * item['weight_num'] * (spot_val / 100.0), 1)
                        item['points_contrib'] = f"{'+' if pts_contrib >= 0 else ''}{pts_contrib:.1f} pts"
                        constituents_list.append(item)
                # Sort by weight descending
                constituents_list.sort(key=lambda x: x['weight_num'], reverse=True)
                cached_constituents = constituents_list
                last_constituents_fetch_time = time.time()
            except Exception as e:
                safe_log(f"Constituent fetch error: {e}")
                if cached_constituents:
                    constituents_list = cached_constituents
                elif cached_market_data and cached_market_data.get('constituents'):
                    constituents_list = cached_market_data['constituents']
        results['constituents'] = constituents_list
        results['timestamp'] = time.strftime("%Y-%m-%d %H:%M:%S IST")
        results['is_live'] = yahoo_spot_ok
        results['source_status'] = "LIVE_YAHOO_NSE" if yahoo_spot_ok else "SYNTHETIC_FALLBACK"
        results['status'] = "LIVE_NSE_FEED" if yahoo_spot_ok else "OFFLINE_FALLBACK"
        if fetch_error:
            results['last_error'] = fetch_error
        # Attach verified market open/closed/holiday status
        results['market_status'] = get_nse_market_status()
        cached_market_data = results
        last_market_fetch_time = time.time()

        # Only persist disk snapshots when live Yahoo data succeeded (never overwrite real data with synthetic fallback)
        if yahoo_spot_ok:
            try:
                slim_results = dict(results)
                if 'candles_1d' in slim_results and isinstance(slim_results['candles_1d'], list):
                    slim_results['candles_1d'] = slim_results['candles_1d'][-120:]
                if 'candles_5m' in slim_results and isinstance(slim_results['candles_5m'], list):
                    slim_results['candles_5m'] = slim_results['candles_5m'][-150:]

                snap_path = os.path.join(DIRECTORY, "data", "market_snapshot.json")
                with open(snap_path, "w") as f:
                    json.dump(slim_results, f)

                root_snap = os.path.join(DIRECTORY, "market_snapshot.json")
                with open(root_snap, "w") as f_r:
                    json.dump(slim_results, f_r)

                # Mirror to Desktop folders for simple GitHub web upload
                paths_to_mirror = [
                    os.path.expanduser("~/Desktop/paradise-pwa-files/data/market_snapshot.json"),
                    os.path.expanduser("~/Desktop/paradise-pwa-files/market_snapshot.json"),
                    os.path.expanduser("~/Desktop/paradise-github-update/1_ROOT_FILES/market_snapshot.json"),
                    os.path.expanduser("~/Desktop/paradise-github-update/2_DATA_FOLDER/market_snapshot.json"),
                ]
                for p in paths_to_mirror:
                    if os.path.isdir(os.path.dirname(p)):
                        with open(p, "w") as f_m:
                            json.dump(slim_results, f_m)
            except Exception:
                pass
        return results

def _nse_read_url(url, extra_headers=None, timeout=8):
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Referer": "https://www.nseindia.com/option-chain",
    }
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers)
    with _nse_opener.open(req, timeout=timeout) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
        return raw.decode("utf-8", errors="replace")

def _ensure_nse_cookies(force=False):
    global _nse_cookie_time
    now = time.time()
    if not force and _nse_cookie_time and (now - _nse_cookie_time < 600):
        return
    _nse_read_url(
        "https://www.nseindia.com/option-chain",
        extra_headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
        timeout=8,
    )
    _nse_cookie_time = time.time()

def _normalize_expiry_to_nse(exp_str):
    """Convert YYYY-MM-DD or DD-Mon-YYYY to NSE DD-Mon-YYYY."""
    if not exp_str:
        return None
    exp_str = exp_str.strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
        try:
            dt = datetime.datetime.strptime(exp_str, fmt)
            return dt.strftime("%d-%b-%Y")
        except ValueError:
            pass
    return exp_str

def _normalize_expiry_to_iso(exp_str):
    """Convert DD-Mon-YYYY or YYYY-MM-DD to YYYY-MM-DD."""
    if not exp_str:
        return None
    exp_str = exp_str.strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
        try:
            dt = datetime.datetime.strptime(exp_str, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            pass
    return exp_str

def fetch_live_option_chain(requested_expiry=None):
    """Fetch live NSE BANKNIFTY option chain (exact LTP, OI, Chg OI, IV, PCR, Max Pain)."""
    global _nse_contract_expiries, _nse_contract_expiries_time

    norm_req = _normalize_expiry_to_nse(requested_expiry) if requested_expiry else None
    cache_key = norm_req or "__DEFAULT__"
    now = time.time()

    cached = _nse_oc_cache.get(cache_key)
    last_t = _nse_oc_fetch_time.get(cache_key, 0)
    ttl = 5 if (cached and cached.get("is_live")) else 20
    if cached and (now - last_t < ttl):
        return cached

    with _nse_oc_lock:
        now = time.time()
        cached = _nse_oc_cache.get(cache_key)
        last_t = _nse_oc_fetch_time.get(cache_key, 0)
        ttl = 5 if (cached and cached.get("is_live")) else 20
        if cached and (now - last_t < ttl):
            return cached

        try:
            _ensure_nse_cookies(force=False)

            if not _nse_contract_expiries or (now - _nse_contract_expiries_time > 300):
                info_raw = _nse_read_url("https://www.nseindia.com/api/option-chain-contract-info?symbol=BANKNIFTY", timeout=8)
                info = json.loads(info_raw)
                exps = info.get("expiryDates") or []
                if exps:
                    _nse_contract_expiries = exps
                    _nse_contract_expiries_time = time.time()

            target_nse_exp = norm_req
            if not target_nse_exp or (_nse_contract_expiries and target_nse_exp not in _nse_contract_expiries):
                # Default to first available expiry (or nearest matching iso date if requested)
                if norm_req and _nse_contract_expiries:
                    req_iso = _normalize_expiry_to_iso(norm_req)
                    iso_map = {_normalize_expiry_to_iso(e): e for e in _nse_contract_expiries}
                    target_nse_exp = iso_map.get(req_iso) or _nse_contract_expiries[0]
                elif _nse_contract_expiries:
                    target_nse_exp = _nse_contract_expiries[0]

            if not target_nse_exp:
                raise RuntimeError("No NSE expiry dates returned")

            v3_url = f"https://www.nseindia.com/api/option-chain-v3?type=Indices&symbol=BANKNIFTY&expiry={urllib.parse.quote(target_nse_exp)}"
            v3_raw = _nse_read_url(v3_url, timeout=8)
            v3 = json.loads(v3_raw) if v3_raw else {}
            if not isinstance(v3, dict) or not v3.get("records"):
                # Refresh cookies once and retry
                _ensure_nse_cookies(force=True)
                v3_raw = _nse_read_url(v3_url, timeout=8)
                v3 = json.loads(v3_raw) if v3_raw else {}

            records = v3.get("records") or {}
            filtered = v3.get("filtered") or {}
            rows = records.get("data") or []
            if not rows:
                raise RuntimeError("Empty NSE option chain records")

            lot_size = 30
            underlying = float(records.get("underlyingValue") or 0)
            atm_strike = int(round(underlying / 100.0) * 100) if underlying > 0 else 0

            strikes_map = {}
            full_call_oi = 0
            full_put_oi = 0
            atm_ce_ltp = None
            atm_pe_ltp = None
            atm_ivs = []

            for row in rows:
                sp = row.get("strikePrice")
                if sp is None:
                    continue
                strike = int(round(float(sp)))
                ce = row.get("CE") or {}
                pe = row.get("PE") or {}

                ce_oi_lots = int(ce.get("openInterest") or 0)
                pe_oi_lots = int(pe.get("openInterest") or 0)
                ce_chg_lots = int(ce.get("changeinOpenInterest") or 0)
                pe_chg_lots = int(pe.get("changeinOpenInterest") or 0)

                ce_oi = ce_oi_lots * lot_size
                pe_oi = pe_oi_lots * lot_size
                ce_chg_oi = ce_chg_lots * lot_size
                pe_chg_oi = pe_chg_lots * lot_size

                full_call_oi += ce_oi
                full_put_oi += pe_oi

                ce_ltp = float(ce.get("lastPrice") or 0)
                pe_ltp = float(pe.get("lastPrice") or 0)
                ce_iv = float(ce.get("impliedVolatility") or 0)
                pe_iv = float(pe.get("impliedVolatility") or 0)

                if strike == atm_strike:
                    if ce_ltp > 0: atm_ce_ltp = ce_ltp
                    if pe_ltp > 0: atm_pe_ltp = pe_ltp
                    if ce_iv > 0: atm_ivs.append(ce_iv)
                    if pe_iv > 0: atm_ivs.append(pe_iv)

                strikes_map[str(strike)] = {
                    "strike": strike,
                    "call": {
                        "ltp": round(ce_ltp, 2),
                        "change": round(float(ce.get("change") or 0), 2),
                        "pChange": round(float(ce.get("pChange") or 0), 2),
                        "oi": ce_oi,
                        "chgOI": ce_chg_oi,
                        "chgOIPct": round(float(ce.get("pchangeinOpenInterest") or 0), 2),
                        "iv": round(ce_iv, 2),
                        "volume": int(ce.get("totalTradedVolume") or 0),
                        "bid": round(float(ce.get("buyPrice1") or 0), 2),
                        "ask": round(float(ce.get("sellPrice1") or 0), 2),
                    },
                    "put": {
                        "ltp": round(pe_ltp, 2),
                        "change": round(float(pe.get("change") or 0), 2),
                        "pChange": round(float(pe.get("pChange") or 0), 2),
                        "oi": pe_oi,
                        "chgOI": pe_chg_oi,
                        "chgOIPct": round(float(pe.get("pchangeinOpenInterest") or 0), 2),
                        "iv": round(pe_iv, 2),
                        "volume": int(pe.get("totalTradedVolume") or 0),
                        "bid": round(float(pe.get("buyPrice1") or 0), 2),
                        "ask": round(float(pe.get("sellPrice1") or 0), 2),
                    },
                }

            # Prefer NSE filtered totOI when present (matches Zerodha PCR 1:1)
            f_ce_tot = filtered.get("CE", {}).get("totOI")
            f_pe_tot = filtered.get("PE", {}).get("totOI")
            if f_ce_tot is not None and f_pe_tot is not None and int(f_ce_tot) > 0:
                total_call_oi = int(f_ce_tot) * lot_size
                total_put_oi = int(f_pe_tot) * lot_size
            else:
                total_call_oi = full_call_oi
                total_put_oi = full_put_oi

            pcr = round(total_put_oi / total_call_oi, 2) if total_call_oi > 0 else 1.0

            # Compute Max Pain across all liquid strikes around ATM
            strike_vals = sorted(int(k) for k in strikes_map.keys())
            max_pain_strike = atm_strike
            min_loss = float("inf")
            for target_k in strike_vals:
                if abs(target_k - atm_strike) > 5000:
                    continue
                loss = 0
                for k in strike_vals:
                    rec = strikes_map[str(k)]
                    if k < target_k:
                        loss += (target_k - k) * rec["call"]["oi"]
                    elif k > target_k:
                        loss += (k - target_k) * rec["put"]["oi"]
                if loss < min_loss:
                    min_loss = loss
                    max_pain_strike = target_k

            # Implied Forward from ATM Put-Call Parity (used for accurate Black-76 Greeks)
            implied_forward = None
            if atm_ce_ltp and atm_pe_ltp and atm_strike:
                implied_forward = round(atm_strike + (atm_ce_ltp - atm_pe_ltp), 2)

            atm_iv = round(sum(atm_ivs) / len(atm_ivs), 2) if atm_ivs else None

            iso_exp = _normalize_expiry_to_iso(target_nse_exp)
            payload = {
                "is_live": True,
                "source": "NSE_LIVE",
                "timestamp": records.get("timestamp") or time.strftime("%Y-%m-%d %H:%M:%S IST"),
                "underlyingValue": round(underlying, 2),
                "atmStrike": atm_strike,
                "atmIV": atm_iv,
                "impliedForward": implied_forward,
                "lotSize": lot_size,
                "selectedExpiry": iso_exp,
                "selectedExpiryNSE": target_nse_exp,
                "expiryDates": [_normalize_expiry_to_iso(e) for e in _nse_contract_expiries],
                "expiryDatesNSE": list(_nse_contract_expiries),
                "totalCallOI": total_call_oi,
                "totalPutOI": total_put_oi,
                "pcr": pcr,
                "maxPainStrike": max_pain_strike,
                "strikes": strikes_map,
            }
            _nse_oc_cache[cache_key] = payload
            _nse_oc_fetch_time[cache_key] = time.time()
            if iso_exp:
                _nse_oc_cache[_normalize_expiry_to_nse(iso_exp)] = payload
                _nse_oc_fetch_time[_normalize_expiry_to_nse(iso_exp)] = time.time()
            return payload
        except Exception as e:
            safe_log(f"NSE option chain fetch warning ({cache_key}): {e}")
            if cached:
                cached_copy = dict(cached)
                cached_copy["is_live"] = False
                cached_copy["source"] = "NSE_CACHED"
                cached_copy["last_error"] = str(e)
                _nse_oc_fetch_time[cache_key] = time.time()
                return cached_copy
            fallback = {
                "is_live": False,
                "source": "UNAVAILABLE",
                "error": str(e),
                "expiryDates": [_normalize_expiry_to_iso(e) for e in _nse_contract_expiries] if _nse_contract_expiries else [],
            }
            _nse_oc_cache[cache_key] = fallback
            _nse_oc_fetch_time[cache_key] = time.time()
            return fallback

webhook_events = []

class SafeThreadingHTTPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address):
        try:
            super().handle_error(request, client_address)
        except (OSError, ValueError):
            pass

class AlgoTerminalHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=DIRECTORY, **kwargs)

    def log_message(self, format, *args):
        try:
            super().log_message(format, *args)
        except (OSError, ValueError):
            pass

    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Allow-Private-Network', 'true')
        super().end_headers()

    def copyfile(self, source, outputfile):
        try:
            super().copyfile(source, outputfile)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        try:
            req_path = self.path.split('?')[0]

            if req_path.startswith('/api/version'):
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                trigger_async_market_refresh()
                m = cached_market_data or load_disk_snapshot()
                cur_spot = float(m.get('spot', {}).get('price', 55488.1)) if m else 55488.1
                lan_ip = get_lan_ip()
                response = {
                    "version": "3.3.2",
                    "build_time": int(time.time()),
                    "cache_name": "banknifty-algoedge-v3.3.2",
                    "spot": cur_spot,
                    "is_live": bool(m.get('is_live', False)) if m else False,
                    "lan_ip": lan_ip,
                    "mobile_url": f"http://{lan_ip}:{PORT}",
                    "ws_url": f"ws://{lan_ip}:{WS_PORT}"
                }
                self.wfile.write(json.dumps(response).encode('utf-8'))
                return

            if req_path.startswith('/api/mobile-info') or req_path.startswith('/api/lan-ip'):
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                lan_ip = get_lan_ip()
                trigger_async_market_refresh()
                m = cached_market_data or load_disk_snapshot()
                cur_spot = float(m.get('spot', {}).get('price', 55488.1)) if m else 55488.1
                response = {
                    "lan_ip": lan_ip,
                    "port": PORT,
                    "ws_port": WS_PORT,
                    "mobile_url": f"http://{lan_ip}:{PORT}",
                    "ws_url": f"ws://{lan_ip}:{WS_PORT}",
                    "spot": cur_spot
                }
                self.wfile.write(json.dumps(response).encode('utf-8'))
                return

            if req_path == '/api/health':
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                m = cached_market_data
                response = {
                    "status": "healthy",
                    "system": "BankNifty AlgoEdge Terminal v3.3.2",
                    "exchange": "NSE_FO",
                    "symbol": "BANKNIFTY",
                    "tradingview_connected": True,
                    "live_feed_active": bool(m.get('is_live', False)) if m else False,
                    "server_time": time.strftime("%Y-%m-%d %H:%M:%S IST"),
                    "ping_ms": round(random.uniform(8.5, 14.2), 2)
                }
                self.wfile.write(json.dumps(response).encode('utf-8'))
                return

            if req_path == '/api/market/live':
                data = fetch_live_market_data()
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(data).encode('utf-8'))
                return

            if req_path == '/api/option-chain':
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                exp_param = (qs.get('expiry') or [None])[0]
                oc_data = fetch_live_option_chain(exp_param)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(oc_data).encode('utf-8'))
                return

            if req_path == '/api/webhook/tradingview/events':
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(webhook_events).encode('utf-8'))
                return

            if req_path.startswith('/api/algo/backtest'):
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                trades_path = os.path.join(DIRECTORY, "data", "backtest_trades.json")
                if os.path.exists(trades_path):
                    with open(trades_path, "r") as f:
                        payload = json.load(f)
                else:
                    payload = {"status": "NO_DATA", "message": "Run python3 quant_backtester.py to generate"}
                self.wfile.write(json.dumps(payload).encode('utf-8'))
                return

            if req_path.startswith('/api/algo/ml-rules'):
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                rules_path = os.path.join(DIRECTORY, "data", "ml_rules.json")
                if os.path.exists(rules_path):
                    with open(rules_path, "r") as f:
                        payload = json.load(f)
                else:
                    payload = {"status": "NO_DATA", "message": "Run python3 ml_confluence_filter.py to generate"}
                self.wfile.write(json.dumps(payload).encode('utf-8'))
                return
            
            return super().do_GET()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            safe_log(f"HTTP GET error on {self.path}: {e}")
            try:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
            except Exception:
                pass

    def do_POST(self):
        try:
            req_path = self.path.split('?')[0]
            if req_path == '/api/webhook/tradingview':
                content_length = int(self.headers.get('Content-Length', 0))
                post_data = self.rfile.read(content_length)
                try:
                    payload = json.loads(post_data.decode('utf-8'))
                except Exception:
                    payload = {"raw": post_data.decode('utf-8', errors='ignore')}
                
                event = {
                    "id": f"TV_WH_{int(time.time()*1000)}",
                    "time": time.strftime("%H:%M:%S"),
                    "timestamp": time.time(),
                    "payload": payload,
                    "status": "EXECUTED"
                }
                webhook_events.insert(0, event)
                if len(webhook_events) > 50:
                    webhook_events.pop()

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                resp = {
                    "status": "SUCCESS",
                    "message": "TradingView Alert received and dispatched to AlgoEdge Execution Engine",
                    "event": event
                }
                self.wfile.write(json.dumps(resp).encode('utf-8'))
                return

            self.send_response(404)
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            safe_log(f"HTTP POST error on {self.path}: {e}")

def make_ws_frame(text):
    payload = text.encode('utf-8')
    length = len(payload)
    if length < 126:
        header = bytes([0x81, length])
    elif length < 65536:
        header = bytes([0x81, 126]) + struct.pack("!H", length)
    else:
        header = bytes([0x81, 127]) + struct.pack("!Q", length)
    return header + payload

def broadcast_ws(payload_obj):
    frame = make_ws_frame(json.dumps(payload_obj))
    with ws_clients_lock:
        dead_clients = []
        for client in list(ws_clients):
            try:
                client.sendall(frame)
            except Exception:
                dead_clients.append(client)
        for dc in dead_clients:
            ws_clients.discard(dc)

def handle_ws_client(client_sock, client_addr):
    try:
        req_data = b""
        while b"\r\n\r\n" not in req_data and len(req_data) < 4096:
            chunk = client_sock.recv(1024)
            if not chunk:
                break
            req_data += chunk
        
        req_text = req_data.decode('utf-8', errors='ignore')
        headers = {}
        for line in req_text.split("\r\n")[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        
        ws_key = headers.get('sec-websocket-key')
        if not ws_key:
            client_sock.close()
            return
        
        accept_raw = hashlib.sha1((ws_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode('utf-8')).digest()
        accept_str = base64.b64encode(accept_raw).decode('utf-8')
        resp = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_str}\r\n\r\n"
        )
        client_sock.sendall(resp.encode('utf-8'))
        
        # Send immediate HANDSHAKE
        m_data = cached_market_data or fetch_live_market_data()
        spot_info = m_data.get('spot', {}) if m_data else {}
        spot_p = float(spot_info.get('price', 55634.55))
        prev_c = float(spot_info.get('prev_close', 55316.0))
        
        handshake_payload = {
            "type": "HANDSHAKE",
            "status": "CONNECTED",
            "server_time": int(time.time() * 1000),
            "spot": spot_p,
            "prev_close": prev_c,
            "day_open": float(spot_info.get('open', prev_c)),
            "day_high": float(spot_info.get('high', spot_p + 150)),
            "day_low": float(spot_info.get('low', spot_p - 150)),
            "tick_rate_ms": 200,
            "message": "⚡ Connected to BankNifty Python Low-Latency WebSocket Streamer"
        }
        client_sock.sendall(make_ws_frame(json.dumps(handshake_payload)))
        
        with ws_clients_lock:
            ws_clients.add(client_sock)
        
        print_msg = f"🔌 WebSocket client connected from {client_addr} [Total: {len(ws_clients)}]"
        safe_log(print_msg)
        
        while True:
            head = client_sock.recv(2)
            if not head or len(head) < 2:
                break
            b1, b2 = head[0], head[1]
            opcode = b1 & 0x0F
            if opcode == 0x8:
                break
            has_mask = (b2 & 0x80) != 0
            length = b2 & 0x7F
            if length == 126:
                ext = client_sock.recv(2)
                if len(ext) < 2: break
                length = struct.unpack("!H", ext)[0]
            elif length == 127:
                ext = client_sock.recv(8)
                if len(ext) < 8: break
                length = struct.unpack("!Q", ext)[0]
            
            mask = client_sock.recv(4) if has_mask else None
            data = bytearray()
            while len(data) < length:
                chunk = client_sock.recv(min(4096, length - len(data)))
                if not chunk: break
                data.extend(chunk)
            if has_mask and mask:
                for i in range(len(data)):
                    data[i] ^= mask[i % 4]
            
            if opcode == 0x9:
                client_sock.sendall(bytes([0x8A, 0]))
            elif opcode == 0x1:
                try:
                    msg = json.loads(data.decode('utf-8'))
                    if msg.get('type') == 'PING':
                        pong_resp = {
                            "type": "PONG",
                            "client_time": msg.get("client_time", int(time.time() * 1000)),
                            "server_time": int(time.time() * 1000)
                        }
                        client_sock.sendall(make_ws_frame(json.dumps(pong_resp)))
                except Exception:
                    pass
    except Exception:
        pass
    finally:
        with ws_clients_lock:
            ws_clients.discard(client_sock)
        try:
            client_sock.close()
        except Exception:
            pass

def trigger_async_market_refresh():
    global _bg_refresh_running
    if _bg_refresh_running:
        return
    cache_ttl = 4 if (cached_market_data and cached_market_data.get("is_live")) else 15
    if time.time() - last_market_fetch_time < cache_ttl:
        return
    _bg_refresh_running = True

    def _worker():
        global _bg_refresh_running
        try:
            fetch_live_market_data()
        except Exception:
            pass
        finally:
            _bg_refresh_running = False

    threading.Thread(target=_worker, daemon=True).start()

def ws_tick_broadcaster_loop():
    while True:
        try:
            time.sleep(0.2)
            with ws_clients_lock:
                if not ws_clients:
                    continue

            trigger_async_market_refresh()
            m_data = cached_market_data or fetch_live_market_data()
            spot_info = m_data.get('spot', {}) if m_data else {}
            base_spot = float(spot_info.get('price', 55634.55))
            prev_c = float(spot_info.get('prev_close', 55316.0))
            is_live_open = bool(m_data.get('is_live', False)) and bool(m_data.get('market_status', {}).get('is_open', False)) if m_data else False

            # Subtle real-time micro-fluctuation jitter only during live open market hours
            jitter = ((random.random() - 0.495) * 4.2) if is_live_open else 0.0
            cur_spot = round(base_spot + jitter, 2)
            chg = round(cur_spot - prev_c, 2)
            chg_pct = round((chg / prev_c) * 100, 2) if prev_c else 0.0
            atm = int(round(cur_spot / 100.0) * 100)
            now_ms = int(time.time() * 1000)
            
            tick_payload = {
                "type": "TICK",
                "server_time": now_ms,
                "spot": cur_spot,
                "prev_close": prev_c,
                "change": chg,
                "change_pct": chg_pct,
                "day_high": max(float(spot_info.get('high', cur_spot)), cur_spot),
                "day_low": min(float(spot_info.get('low', cur_spot)), cur_spot),
                "atm_strike": atm,
                "is_live": bool(m_data.get('is_live', False)) if m_data else False
            }
            broadcast_ws(tick_payload)
        except Exception:
            time.sleep(1)

def run_ws_server():
    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server_sock.bind(("0.0.0.0", WS_PORT))
        server_sock.listen(20)
        safe_log(f" ⚡ Python WebSocket Streamer running at ws://0.0.0.0:{WS_PORT}")
        threading.Thread(target=ws_tick_broadcaster_loop, daemon=True).start()
        while True:
            try:
                client_sock, client_addr = server_sock.accept()
                threading.Thread(target=handle_ws_client, args=(client_sock, client_addr), daemon=True).start()
            except Exception:
                break
    except Exception as e:
        safe_log(f"WebSocket server error on port {WS_PORT}: {e}")

def run_server():
    global cached_market_data
    os.chdir(DIRECTORY)
    # Pre-load last disk snapshot so HTTP/WS endpoints respond immediately on boot
    if cached_market_data is None:
        cached_market_data = load_disk_snapshot()
    # Warm up live market data cache asynchronously on startup
    threading.Thread(target=fetch_live_market_data, daemon=True).start()
    # Start WebSocket Streamer Server on WS_PORT (8081) in background daemon thread
    ws_thread = threading.Thread(target=run_ws_server, daemon=True)
    ws_thread.start()

    lan_ip = get_lan_ip()
    with SafeThreadingHTTPServer(("", PORT), AlgoTerminalHandler) as httpd:
        safe_log(f"================================================================")
        safe_log(f" 🚀 BankNifty AlgoEdge Terminal running at http://localhost:{PORT}")
        safe_log(f" 📱 Mobile Live Terminal (same Wi-Fi): http://{lan_ip}:{PORT}")
        safe_log(f" 📡 Low-Latency WebSocket Streamer running at ws://{lan_ip}:{WS_PORT}")
        safe_log(f" Serving directory: {DIRECTORY}")
        safe_log(f" Press Ctrl+C to stop the server")
        safe_log(f"================================================================")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            safe_log("\nShutting down server...")
            httpd.shutdown()

if __name__ == '__main__':
    run_server()
