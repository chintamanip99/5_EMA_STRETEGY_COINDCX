import socketio
import json
import math
import threading
import pandas as pd
import numpy as np
import talib
import datetime
import requests
from typing import Dict, List, Optional, Tuple
import time
from flask import Flask, jsonify
from flask_cors import CORS

# =====================================================================
# STRATEGY (candles of TIMEFRAME_MINUTES)
#  1) Alert : last CLOSED candle GREEN with High < EMA5 (bullish)
#             last CLOSED candle RED   with Low  > EMA5 (bearish)
#  2) Entry : LIVE TICK breaks alert High (+ENTRY_BUFFER) / Low (-ENTRY_BUFFER)
#             during the IMMEDIATE next candle only
#  3) SL    : alert candle Low (long) / High (short)
#  4) Target: entry +/- REWARD_MULTIPLE x |entry - SL|
#  5) Exits : checked on EVERY websocket tick
#  6) No session / square-off limits - stop with Ctrl+C
#  7) Capital per trade: MAX_CAPITAL_PER_TRADE USDT
# =====================================================================

# ==================== TIMEFRAME CONFIG ====================
TIMEFRAME_MINUTES = 5
TIMEFRAME_MS = TIMEFRAME_MINUTES * 60 * 1000
_INTERVAL_MAP = {
    1: "1m", 3: "3m", 5: "5m", 15: "15m", 30: "30m",
    60: "1h", 120: "2h", 240: "4h", 1440: "1d",
}
COINDCX_INTERVAL = _INTERVAL_MAP.get(TIMEFRAME_MINUTES, f"{TIMEFRAME_MINUTES}m")
WS_CHANNEL_SUFFIX = COINDCX_INTERVAL
PAIR = "B-STRK_USDT"

REST_SUPPORTED_INTERVALS = {"1m": 60_000, "15m": 900_000, "1h": 3_600_000, "1d": 86_400_000}
REST_INTERVAL = COINDCX_INTERVAL if COINDCX_INTERVAL in REST_SUPPORTED_INTERVALS else "1m"
REST_INTERVAL_MS = REST_SUPPORTED_INTERVALS[REST_INTERVAL]

# ==================== HISTORY FETCH CONFIG ====================
HISTORY_DAYS = 5
HISTORY_CANDLES = 1000
USE_SYNTHETIC_FALLBACK = False

# ==================== TRADE CONFIG ====================
MAX_CAPITAL_PER_TRADE = 1000.0
QTY_STEP = 1.0
ENTRY_BUFFER = 0.0
REWARD_MULTIPLE = 1.0            # R:R = 1:REWARD_MULTIPLE

# ==================== API CONFIG ====================
API_HOST = "0.0.0.0"
API_PORT = 5002
PAPER_TRADING = True

# ==================== GLOBAL VARIABLES ====================
full_data = []
LOOKBACK = 100
position = None
alert_candle = None
candle_counter = 0
initial_balance = 1000
INITIAL_CAPITAL = float(initial_balance)
current_balance = float(initial_balance)   # REALIZED balance (updates when a trade closes)
pnl = 0.0                                  # REALIZED P&L (sum of closed trades)
last_processed_candle_ts = None

# ---- shared state used by the Flask thread ----
state_lock = threading.RLock()
last_price: Optional[float] = None
trade_history: List[Dict] = []
bot_started_at = datetime.datetime.now()
ws_connected = False

# ==================== CLOSED-CANDLE VERIFICATION ====================
VERIFY_CLOSED_CANDLE = True
REQUIRE_VERIFIED_CANDLE = True
VERIFY_RETRIES = 3
VERIFY_DELAY_S = 1.5
FINALITY_GRACE_MS = 5000


# =====================================================================
# FLASK API
# =====================================================================
app = Flask(__name__)
CORS(app)


def _unrealized_pnl(pos: Optional[Dict], price: Optional[float]) -> float:
    """Live (open) P&L of the current position at `price`."""
    if pos is None or price is None:
        return 0.0
    size = pos.get('position_size', 0.0)
    if pos['type'] == 'long':
        return (price - pos['entry']) * size
    return (pos['entry'] - price) * size


def build_snapshot() -> Dict:
    """Thread-safe snapshot of everything the dashboard needs."""
    with state_lock:
        price = last_price
        live_pnl = _unrealized_pnl(position, price)          # current (open) trade P&L
        realized_pnl = float(pnl)                             # closed trades P&L ("till now")
        realized_balance = float(current_balance)             # balance after closed trades
        equity = realized_balance + live_pnl                  # balance incl. open trade

        wins = sum(1 for t in trade_history if t['pnl'] > 0)
        losses = sum(1 for t in trade_history if t['pnl'] <= 0)
        total_trades = len(trade_history)

        pos_out = None
        if position is not None:
            p = position
            notional = p.get('notional', 0.0)
            pos_out = {
                "type": p['type'],
                "entry_price": p['entry'],
                "sl_price": p['sl'],
                "target_price": p['tp'],
                "qty": p['position_size'],
                "capital_used": notional,
                "risk_per_unit": p['risk_per_unit'],
                "reward_per_unit": p['reward_per_unit'],
                "max_loss": p['risk_per_unit'] * p['position_size'],
                "max_profit": p['reward_per_unit'] * p['position_size'],
                "entry_time": p['entry_time'],
                "timeframe": p.get('timeframe'),
                "live_pnl": live_pnl,
                "live_pnl_pct": (live_pnl / notional * 100) if notional else 0.0,
                "last_price": price,
            }

        alert_out = None
        if alert_candle is not None:
            d = alert_candle['data']
            alert_out = {
                "type": alert_candle['type'],
                "high": float(d['High']),
                "low": float(d['Low']),
                "entry_trigger": (float(d['High']) + ENTRY_BUFFER
                                  if alert_candle['type'] == 'bullish'
                                  else float(d['Low']) - ENTRY_BUFFER),
            }

        return {
            "pair": PAIR,
            "timeframe": f"{TIMEFRAME_MINUTES}m",
            "paper_trading": PAPER_TRADING,
            "ws_connected": ws_connected,
            "server_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "started_at": bot_started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "last_price": price,
            "initial_capital": INITIAL_CAPITAL,

            # --- balances ---
            "balance_till_now": realized_balance,   # realized (closed trades only)
            "current_balance": equity,              # realized + open-trade P&L (live)

            # --- P&L ---
            "pnl_till_now": realized_pnl,           # realized (closed trades only)
            "current_pnl": live_pnl,                # open trade P&L (live)
            "total_pnl": realized_pnl + live_pnl,   # realized + live
            "total_pnl_pct": ((equity - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100)
                             if INITIAL_CAPITAL else 0.0,

            # --- position / alert ---
            "position": pos_out,
            "alert": alert_out,

            # --- stats ---
            "stats": {
                "total_trades": total_trades,
                "wins": wins,
                "losses": losses,
                "win_rate": (wins / total_trades * 100) if total_trades else 0.0,
            },
        }


@app.route("/fetch_balance", methods=["GET"])
@app.route("/status", methods=["GET"])
def fetch_balance():
    return jsonify(build_snapshot())


@app.route("/trades", methods=["GET"])
def get_trades():
    with state_lock:
        return jsonify({"trades": list(reversed(trade_history))})


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True})


def run_flask():
    app.run(host=API_HOST, port=API_PORT, threaded=True, use_reloader=False)


# ==================== DATA FUNCTIONS ====================

def clean_full_data(data: List[Dict]) -> List[Dict]:
    if not data:
        return []
    valid = []
    for item in data:
        if not isinstance(item, dict):
            continue
        if not all(k in item for k in ['Open', 'High', 'Low', 'Close', 'Volume', 'timestamp']):
            continue
        if not (0 < item['Open'] < 100000 and
                0 < item['High'] < 100000 and
                0 < item['Low'] < 100000 and
                0 < item['Close'] < 100000 and
                item['Volume'] >= 0):
            continue
        if not (item['Low'] <= item['Open'] <= item['High'] and
                item['Low'] <= item['Close'] <= item['High']):
            continue
        valid.append(item)
    if not valid:
        return []
    by_ts: Dict[int, Dict] = {}
    for row in valid:
        by_ts[int(row['timestamp'])] = row
    return [by_ts[ts] for ts in sorted(by_ts.keys())]


def _parse_rest_candle(d: Dict, fallback_ts: int = 0, seq: int = 0) -> Dict:
    ts = int(d.get("time", fallback_ts))
    ts = (ts // REST_INTERVAL_MS) * REST_INTERVAL_MS
    return {
        'Open': float(d.get("open", 0)),
        'High': float(d.get("high", 0)),
        'Low': float(d.get("low", 0)),
        'Close': float(d.get("close", 0)),
        'Volume': float(d.get("volume", 0)),
        'timestamp': ts,
        'sequence': seq,
    }


def _resample_candles(rows: List[Dict]) -> List[Dict]:
    if not rows or REST_INTERVAL_MS == TIMEFRAME_MS:
        return rows
    out: Dict[int, Dict] = {}
    for r in sorted(rows, key=lambda x: x['timestamp']):
        b = (int(r['timestamp']) // TIMEFRAME_MS) * TIMEFRAME_MS
        if b not in out:
            out[b] = {'Open': r['Open'], 'High': r['High'], 'Low': r['Low'],
                      'Close': r['Close'], 'Volume': r['Volume'],
                      'timestamp': b, 'sequence': 0}
        else:
            c = out[b]
            c['High'] = max(c['High'], r['High'])
            c['Low'] = min(c['Low'], r['Low'])
            c['Close'] = r['Close']
            c['Volume'] += r['Volume']
    return [out[k] for k in sorted(out)]


def _get_candles(start_ms: Optional[int] = None,
                 end_ms: Optional[int] = None,
                 limit: Optional[int] = 1000) -> List[Dict]:
    params = {"pair": PAIR, "interval": REST_INTERVAL}
    if limit is not None:
        params["limit"] = int(min(limit, 1000))
    if start_ms is not None:
        params["startTime"] = int(start_ms)
    if end_ms is not None:
        params["endTime"] = int(end_ms)
    resp = requests.get("https://public.coindcx.com/market_data/candles",
                        params=params, timeout=30)
    if not resp.ok:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    if not isinstance(data, list):
        raise RuntimeError(f"Unexpected response: {str(data)[:200]}")
    return data


def fetch_historical_data():
    end_ms = int(datetime.datetime.now().timestamp() * 1000)
    start_ms_days = int((datetime.datetime.now()
                         - datetime.timedelta(days=HISTORY_DAYS)).timestamp() * 1000)
    attempts = [
        (f"{HISTORY_DAYS}-day range", start_ms_days, end_ms, None),
        (f"last {HISTORY_CANDLES} candles", end_ms - HISTORY_CANDLES * REST_INTERVAL_MS,
         end_ms, HISTORY_CANDLES),
        ("latest", None, None, 500),
    ]
    for name, start_ms, stop_ms, limit in attempts:
        try:
            data = _get_candles(start_ms, stop_ms, limit)
            raw_rows = []
            for i, d in enumerate(data):
                if isinstance(d, dict):
                    fallback = end_ms - (len(data) - i) * REST_INTERVAL_MS
                    raw_rows.append(_parse_rest_candle(d, fallback, i))
            raw_rows = clean_full_data(raw_rows)
            candles = _resample_candles(raw_rows)
            for i, c in enumerate(candles):
                c['sequence'] = i
            if candles:
                note = (f", resampled from {len(raw_rows)} x {REST_INTERVAL}"
                        if REST_INTERVAL_MS != TIMEFRAME_MS else "")
                print(f"✅ Fetched {len(candles)} historical {COINDCX_INTERVAL} "
                      f"candles ({name} request{note})")
                if len(candles) < LOOKBACK:
                    print(f"⚠️ Only {len(candles)} candles (< LOOKBACK={LOOKBACK}); "
                          f"waiting for live candles before trading.")
                return candles
            print(f"⚠️ Historical fetch ({name}) returned no valid candles")
        except Exception as e:
            print(f"❌ Historical fetch ({name}) failed: {e}")

    if USE_SYNTHETIC_FALLBACK:
        return generate_synthetic_data()
    print("⚠️ No historical data available. Candles will be built from the websocket; "
          f"signals start after {LOOKBACK} candles ({LOOKBACK * TIMEFRAME_MINUTES} min).")
    return []


def fetch_closed_candle(ts: int) -> Optional[Dict]:
    final_at_s = (ts + TIMEFRAME_MS + FINALITY_GRACE_MS) / 1000.0
    wait = final_at_s - time.time()
    if wait > 0:
        time.sleep(min(wait, FINALITY_GRACE_MS / 1000.0 + 1.0))

    for attempt in range(1, VERIFY_RETRIES + 1):
        try:
            per_bucket = max(1, TIMEFRAME_MS // REST_INTERVAL_MS)
            data = _get_candles(ts - REST_INTERVAL_MS, ts + TIMEFRAME_MS,
                                limit=per_bucket + 3)
            raw_rows = []
            for d in data:
                if isinstance(d, dict):
                    r = _parse_rest_candle(d, 0, 0)
                    if ts <= r['timestamp'] < ts + TIMEFRAME_MS:
                        raw_rows.append(r)
            raw_rows = clean_full_data(raw_rows)
            for c in _resample_candles(raw_rows):
                if c['timestamp'] == ts:
                    return c
        except Exception as e:
            print(f"\n⚠️ Verify fetch attempt {attempt} failed: {e}")
        if attempt < VERIFY_RETRIES:
            time.sleep(VERIFY_DELAY_S)
    return None


def sync_closed_candle(df: pd.DataFrame) -> Tuple[pd.DataFrame, bool]:
    global full_data
    if not VERIFY_CLOSED_CANDLE or len(df) < 3:
        return df, True

    ts = int(df['timestamp'].iloc[-2])
    official = fetch_closed_candle(ts)
    if official is None:
        return df, False

    old_h = float(df['High'].iloc[-2])
    old_l = float(df['Low'].iloc[-2])
    if abs(old_h - official['High']) > 0 or abs(old_l - official['Low']) > 0:
        print(f"\n🔧 Closed candle corrected via REST: "
              f"H {old_h:.8f}→{official['High']:.8f}  L {old_l:.8f}→{official['Low']:.8f}")

    for i in range(len(full_data) - 1, -1, -1):
        if full_data[i]['timestamp'] == ts:
            official['sequence'] = full_data[i].get('sequence', 0)
            full_data[i] = official
            break

    df = df.copy()
    row_idx = df.index[-2]
    for col in ['Open', 'High', 'Low', 'Close', 'Volume']:
        df.loc[row_idx, col] = official[col]
    df = calculate_indicators(df)
    return df, True


def generate_synthetic_data():
    global candle_counter
    base_price = 0.00012
    data = []
    now_ms = int(time.time() * 1000)
    now_ms = (now_ms // TIMEFRAME_MS) * TIMEFRAME_MS
    for i in range(1000):
        close_price = base_price * (1 + np.random.normal(0, 0.002))
        open_price = close_price * (1 + np.random.normal(0, 0.001))
        high_price = max(open_price, close_price) * (1 + abs(np.random.normal(0, 0.0015)))
        low_price = min(open_price, close_price) * (1 - abs(np.random.normal(0, 0.0015)))
        ts = now_ms - (1000 - i) * TIMEFRAME_MS
        data.append({
            'Open': open_price, 'High': high_price, 'Low': low_price,
            'Close': close_price, 'Volume': np.random.uniform(1000, 10000),
            'timestamp': ts, 'sequence': candle_counter + i
        })
    candle_counter += 1000
    data = clean_full_data(data)
    print(f"⚠️ Generated {len(data)} synthetic {COINDCX_INTERVAL} candles")
    return data


# ==================== INDICATOR FUNCTIONS ====================

def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    if len(df) < 5:
        return df
    df = df.copy()
    df['ema_5'] = talib.EMA(df['Close'], timeperiod=5)
    return df


# ==================== POSITION SIZING ====================

def calculate_position_size(entry_price: float) -> float:
    if entry_price <= 0 or not np.isfinite(entry_price):
        return 0.0
    with state_lock:
        capital = min(MAX_CAPITAL_PER_TRADE, current_balance)
    if capital <= 0:
        return 0.0
    raw_qty = capital / entry_price
    qty = math.floor(raw_qty / QTY_STEP) * QTY_STEP
    while qty > 0 and qty * entry_price > capital:
        qty -= QTY_STEP
    return max(float(qty), 0.0)


# ==================== STRATEGY FUNCTIONS ====================

def check_alert_candle(df: pd.DataFrame) -> Tuple[Optional[Dict], Optional[str], Optional[int]]:
    if len(df) < 6 or 'ema_5' not in df.columns:
        return None, None, None

    last_idx = len(df) - 2
    row = df.iloc[last_idx]
    ema5 = row['ema_5']
    if pd.isna(ema5) or ema5 <= 0:
        return None, None, None
    ema5 = float(ema5)

    last_candle = row.to_dict()
    o = float(last_candle['Open'])
    h = float(last_candle['High'])
    l = float(last_candle['Low'])
    c = float(last_candle['Close'])

    if c > o:
        if h < ema5:
            stored = dict(last_candle)
            stored['ema5_at_alert'] = ema5
            print(f"\n🔎 BULL ACCEPT: O={o:.10f} H={h:.10f} C={c:.10f} "
                  f"EMA5={ema5:.10f} (H < EMA5)")
            return stored, 'bullish', last_idx
        print(f"\n🚫 BULL REJECTED (touching/above EMA5): H={h:.10f} EMA5={ema5:.10f}")
        return None, None, None

    elif c < o:
        if l > ema5:
            stored = dict(last_candle)
            stored['ema5_at_alert'] = ema5
            print(f"\n🔎 BEAR ACCEPT: O={o:.10f} L={l:.10f} C={c:.10f} "
                  f"EMA5={ema5:.10f} (L > EMA5)")
            return stored, 'bearish', last_idx
        print(f"\n🚫 BEAR REJECTED (touching/below EMA5): L={l:.10f} EMA5={ema5:.10f}")
        return None, None, None

    return None, None, None


def _resolve_alert_index(df: pd.DataFrame, alert_ts: int) -> Optional[int]:
    matches = df.index[df['timestamp'] == alert_ts].tolist()
    if not matches:
        return None
    return int(matches[0])


def check_breakout_live(df: pd.DataFrame,
                        alert_candle_data: Dict,
                        alert_type: str,
                        alert_ts: int,
                        tick_price: float) -> Tuple[bool, bool, Optional[float]]:
    alert_idx = _resolve_alert_index(df, alert_ts)
    if alert_idx is None:
        return False, True, None

    next_idx = alert_idx + 1
    if next_idx >= len(df):
        return False, False, None

    is_forming = (next_idx == len(df) - 1)
    if not is_forming:
        return False, True, None

    if alert_type == 'bullish':
        trigger = float(alert_candle_data['High']) + ENTRY_BUFFER
        if tick_price > trigger:
            return True, False, tick_price
    else:
        trigger = float(alert_candle_data['Low']) - ENTRY_BUFFER
        if tick_price < trigger:
            return True, False, tick_price

    return False, False, None


def enter_position(alert_candle_data: Dict,
                   alert_type: str,
                   entry_price: float,
                   entry_candle_ts: Optional[int] = None) -> Optional[Dict]:
    if alert_type == 'bullish':
        stop_loss = alert_candle_data['Low']
        risk = entry_price - stop_loss
        if risk <= 0:
            print("⚠️ Invalid risk for bullish entry. Skipping.")
            return None
        take_profit = entry_price + (REWARD_MULTIPLE * risk)
        pos_type = 'long'
    else:
        stop_loss = alert_candle_data['High']
        risk = stop_loss - entry_price
        if risk <= 0:
            print("⚠️ Invalid risk for bearish entry. Skipping.")
            return None
        take_profit = entry_price - (REWARD_MULTIPLE * risk)
        pos_type = 'short'

    size = calculate_position_size(entry_price)
    if size <= 0 or not np.isfinite(size):
        print("⚠️ Position size is zero (capital too small for one step). Skipping.")
        return None

    notional = size * entry_price
    reward_per_unit = REWARD_MULTIPLE * risk
    new_position = {
        'type': pos_type,
        'entry': float(entry_price),
        'sl': float(stop_loss),
        'tp': float(take_profit),
        'alert_candle': alert_candle_data,
        'entry_time': datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        'position_size': float(size),
        'notional': float(notional),
        'risk_per_unit': float(risk),
        'reward_per_unit': float(reward_per_unit),
        'timeframe': f"{TIMEFRAME_MINUTES}m",
        'entry_candle_ts': entry_candle_ts,
    }

    emoji = "📈" if pos_type == 'long' else "📉"
    alert_time = datetime.datetime.fromtimestamp(
        int(alert_candle_data['timestamp']) / 1000).strftime("%Y-%m-%d %H:%M")
    print(f"\n{emoji} ENTERING {pos_type.upper()} POSITION [{TIMEFRAME_MINUTES}m]:")
    print(f"  Alert candle @ {alert_time}: "
          f"O={alert_candle_data['Open']:.8f} H={alert_candle_data['High']:.8f} "
          f"L={alert_candle_data['Low']:.8f} C={alert_candle_data['Close']:.8f}")
    print(f"  EMA5@alert={alert_candle_data.get('ema5_at_alert', 0):.8f}")
    print(f"  Entry (live tick): ${entry_price:.8f}")
    print(f"  Stop Loss: ${stop_loss:.8f}  (risk/unit: ${risk:.8f})")
    print(f"  Take Profit: ${take_profit:.8f}  (reward/unit: ${reward_per_unit:.8f})")
    print(f"  R:R = 1:{REWARD_MULTIPLE:g}")
    print(f"  Qty: {size:g} units | Capital used: ${notional:.2f} "
          f"(cap ${MAX_CAPITAL_PER_TRADE:.2f})")
    print(f"  Max loss ≈ ${risk * size:.4f} | Target ≈ ${reward_per_unit * size:.4f}")
    return new_position


def manage_position(pos: Dict, tick_price: float) -> Tuple[Optional[Dict], bool]:
    """Exits checked on EVERY tick. Updates realized balance/P&L under the lock."""
    global current_balance, pnl
    if pos is None:
        return None, False

    position_type = pos['type']
    entry_price = pos['entry']
    stop_loss = pos['sl']
    take_profit = pos['tp']
    size = pos.get('position_size', 0.0)

    exit_reason = ""
    if position_type == 'long':
        if tick_price <= stop_loss:
            exit_reason = "STOP LOSS"
        elif tick_price >= take_profit:
            exit_reason = "TAKE PROFIT"
    else:
        if tick_price >= stop_loss:
            exit_reason = "STOP LOSS"
        elif tick_price <= take_profit:
            exit_reason = "TAKE PROFIT"

    if exit_reason:
        exit_price = tick_price
        if position_type == 'long':
            pnl_amount = (exit_price - entry_price) * size
        else:
            pnl_amount = (entry_price - exit_price) * size

        with state_lock:
            current_balance += pnl_amount
            pnl += pnl_amount
            trade_history.append({
                "type": position_type,
                "entry_price": entry_price,
                "exit_price": float(exit_price),
                "sl_price": stop_loss,
                "target_price": take_profit,
                "qty": size,
                "entry_time": pos['entry_time'],
                "exit_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "exit_reason": exit_reason,
                "pnl": float(pnl_amount),
                "balance_after": float(current_balance),
            })
            bal = current_balance

        print(f"\n🔴 CLOSED {position_type.upper()} ({exit_reason}):")
        print(f"  Entry: ${entry_price:.8f} | Exit (tick): ${exit_price:.8f}")
        print(f"  P&L: ${pnl_amount:.4f} | Balance: ${bal:.2f}")
        return None, True
    return pos, False


# ==================== DISPLAY FUNCTIONS ====================

def print_status_line(df: pd.DataFrame, pos: Optional[Dict], alert: Optional[Dict]):
    try:
        if len(df) < 2:
            return
        current_price = df['Close'].iloc[-1]
        ema5_current = df['ema_5'].iloc[-1] if 'ema_5' in df.columns else None
        ema5_valid = ema5_current is not None and not pd.isna(ema5_current)

        position_pnl = _unrealized_pnl(pos, float(current_price))

        alert_status = "None"
        if alert is not None:
            alert_status = alert['type'].upper()

        with state_lock:
            bal, total = current_balance, pnl

        parts = [f"⏱️{TIMEFRAME_MINUTES}m", f"💰 ${current_price:.8f}"]
        if ema5_valid:
            parts.append(f"EMA5: ${ema5_current:.8f}")
        parts.append(f"💼${bal:.2f}")
        parts.append(f"P&L:${total:.2f}")
        if pos is not None:
            color = "🟢" if position_pnl >= 0 else "🔴"
            parts.append(f"{color}{pos['type'][:3].upper()}:${position_pnl:.4f}")
        parts.append(f"🚨{alert_status}")
        print("\r" + " | ".join(parts) + " " * 20, end="", flush=True)
    except Exception as e:
        print(f"\n❌ Error in status line: {e}")


def print_alert_details(df: pd.DataFrame, alert_candle_data: Dict, alert_type: str):
    ema5 = alert_candle_data.get('ema5_at_alert')
    if ema5 is None:
        return
    name = "BULLISH" if alert_type == 'bullish' else "BEARISH"
    print(f"\n🎯 {name} ALERT CANDLE DETAILS [{TIMEFRAME_MINUTES}m]:")
    print(f"  Candle: O=${alert_candle_data['Open']:.8f} "
          f"H=${alert_candle_data['High']:.8f} "
          f"L=${alert_candle_data['Low']:.8f} "
          f"C=${alert_candle_data['Close']:.8f}")
    print(f"  EMA5@alert: ${ema5:.8f}")
    if alert_type == 'bullish':
        print(f"  Rule: green candle, High < EMA5 (not touching)")
        print(f"  → Entry trigger (tick): > ${alert_candle_data['High'] + ENTRY_BUFFER:.8f}")
        print(f"  → Stop Loss: ${alert_candle_data['Low']:.8f}")
    else:
        print(f"  Rule: red candle, Low > EMA5 (not touching)")
        print(f"  → Entry trigger (tick): < ${alert_candle_data['Low'] - ENTRY_BUFFER:.8f}")
        print(f"  → Stop Loss: ${alert_candle_data['High']:.8f}")


# ==================== MAIN PROCESSING ====================

def _try_breakout_entry(df: pd.DataFrame, current_price: float):
    global position, alert_candle
    if position is not None or alert_candle is None:
        return

    breakout, invalidated, fill_price = check_breakout_live(
        df,
        alert_candle['data'],
        alert_candle['type'],
        alert_candle['timestamp'],
        current_price,
    )
    if breakout:
        new_pos = enter_position(
            alert_candle['data'],
            alert_candle['type'],
            entry_price=fill_price,
            entry_candle_ts=int(df['timestamp'].iloc[-1]),
        )
        if new_pos is not None:
            with state_lock:
                position = new_pos
                alert_candle = None
    elif invalidated:
        print(f"\n⚠️ {alert_candle['type'].upper()} alert INVALIDATED — "
              f"next candle closed without breakout.")
        with state_lock:
            alert_candle = None


def process_data(df: pd.DataFrame, is_candle_close: bool = False):
    global position, alert_candle, last_price

    try:
        df = calculate_indicators(df)
        current_price = float(df['Close'].iloc[-1])   # latest tick

        # publish latest price for the API (every tick)
        with state_lock:
            last_price = current_price

        # 1. Exits - every tick
        if position is not None:
            with state_lock:
                position, closed = manage_position(position, current_price)
                if closed:
                    alert_candle = None

        # 2. Live-tick breakout on the immediately next candle
        _try_breakout_entry(df, current_price)

        # 3. Detect a new alert ONLY when a candle has just closed
        if is_candle_close and position is None and alert_candle is None and len(df) >= 6:
            df, verified = sync_closed_candle(df)
            if verified or not REQUIRE_VERIFIED_CANDLE:
                if not verified:
                    print("\n⚠️ Could not verify closed candle via REST; using websocket data.")
                detected, alert_type, alert_idx = check_alert_candle(df)
                if detected is not None:
                    with state_lock:
                        alert_candle = {
                            'data': detected,
                            'type': alert_type,
                            'timestamp': int(detected['timestamp']),
                            'candle_index': alert_idx,
                        }
                    print(f"\n\n🚨 NEW {alert_type.upper()} ALERT CANDLE DETECTED [{TIMEFRAME_MINUTES}m]!")
                    print_alert_details(df, detected, alert_type)
                    _try_breakout_entry(df, current_price)
            else:
                print("\n⏭️ Closed candle could not be verified via REST — alert check skipped.")

        print_status_line(df, position, alert_candle)

    except Exception as e:
        print(f"\n❌ Processing error: {e}")
        import traceback
        traceback.print_exc()


# ==================== WEBSOCKET FUNCTIONS ====================

def _bucket_ts(ts_ms: int) -> int:
    return (int(ts_ms) // TIMEFRAME_MS) * TIMEFRAME_MS


def start_websocket():
    socketEndpoint = 'wss://stream.coindcx.com'
    sio = socketio.Client()
    global full_data, candle_counter

    channel = f"{PAIR}_{WS_CHANNEL_SUFFIX}-futures"

    @sio.event
    def connect():
        global ws_connected
        ws_connected = True
        print("\n✅ Connected to WebSocket!")
        sio.emit('join', {'channelName': channel})
        print(f"✅ Subscribed to {channel}\n")

    @sio.on('candlestick')
    def on_message(response):
        global full_data, candle_counter, last_processed_candle_ts
        try:
            data = None
            if isinstance(response, dict):
                if 'data' in response:
                    try:
                        data_json = json.loads(response['data'])
                        if isinstance(data_json, dict) and 'data' in data_json:
                            data = data_json['data']
                            if isinstance(data, list) and len(data) > 0:
                                data = data[0]
                        else:
                            data = data_json
                    except Exception:
                        data = response
                else:
                    data = response
            else:
                data = response

            if not isinstance(data, dict):
                return

            o = float(data.get('open', 0))
            h = float(data.get('high', 0))
            l = float(data.get('low', 0))
            c = float(data.get('close', 0))
            v = float(data.get('volume', 0))
            if not all([o > 0, h > 0, l > 0, c > 0]):
                return

            raw_ts = data.get('time', data.get('timestamp', time.time() * 1000))
            ts = _bucket_ts(int(raw_ts))

            ohlcv = {
                'Open': o, 'High': h, 'Low': l, 'Close': c, 'Volume': v,
                'timestamp': ts, 'sequence': candle_counter,
            }

            candle_closed = False
            if full_data and full_data[-1]['timestamp'] == ts:
                full_data[-1] = ohlcv
            else:
                if full_data and full_data[-1]['timestamp'] != ts:
                    candle_closed = True
                    last_processed_candle_ts = full_data[-1]['timestamp']
                candle_counter += 1
                ohlcv['sequence'] = candle_counter
                full_data.append(ohlcv)

            if len(full_data) > 1000:
                full_data = full_data[-1000:]
            full_data = clean_full_data(full_data)

            if len(full_data) >= LOOKBACK:
                df = pd.DataFrame(full_data)
                process_data(df, is_candle_close=candle_closed)
            else:
                # still publish the live price before enough history exists
                global last_price
                with state_lock:
                    last_price = c

        except Exception as e:
            print(f"\n❌ WebSocket error: {e}")

    @sio.event
    def disconnect():
        global ws_connected
        ws_connected = False
        print("\n❌ Disconnected from WebSocket")

    try:
        print("🔌 Connecting to WebSocket...  (Ctrl+C to stop)")
        sio.connect(socketEndpoint, transports=['websocket'])
        sio.wait()
    except KeyboardInterrupt:
        print("\n\n🛑 Stopped by user (Ctrl+C).")
        try:
            sio.disconnect()
        except Exception:
            pass
    except Exception as e:
        print(f"❌ Connection failed: {e}")


# ==================== MAIN FUNCTION ====================

def main():
    global full_data, alert_candle

    print("=" * 80)
    print(f"🚀 EMA5 ALERT CANDLE STRATEGY — {TIMEFRAME_MINUTES}m")
    print("=" * 80)
    print("\n📊 STRATEGY RULES:")
    print("🐂 BULLISH: last closed candle GREEN, High < EMA5 (not touching)")
    print("🐻 BEARISH: last closed candle RED,   Low  > EMA5 (not touching)")
    print(f"🎯 ENTRY: LIVE TICK breaks alert High (+{ENTRY_BUFFER:g}) / Low (-{ENTRY_BUFFER:g}) "
          "in the immediate next candle")
    print("🛑 STOP LOSS: Alert candle Low (bull) / High (bear)")
    print(f"🎯 TAKE PROFIT: {REWARD_MULTIPLE:g}x risk  (R:R = 1:{REWARD_MULTIPLE:g})")
    print("🔁 EXITS: checked on every tick")
    print(f"💵 CAPITAL PER TRADE: max ${MAX_CAPITAL_PER_TRADE:.2f} USDT "
          f"(qty = capital / entry price, step {QTY_STEP:g})")
    print(f"⏱️ TIMEFRAME: {TIMEFRAME_MINUTES}m   |   No session limits — Ctrl+C to stop")
    print(f"✔️ CLOSED-CANDLE VERIFY (REST): {'ON' if VERIFY_CLOSED_CANDLE else 'OFF'}")
    print("=" * 80)
    print(f"\n💰 Initial Balance: ${initial_balance:.2f}")

    # ---- start Flask API in a background thread ----
    threading.Thread(target=run_flask, daemon=True, name="flask-api").start()
    print(f"🌐 API running on http://{API_HOST}:{API_PORT}/fetch_balance")

    print("\n📥 Loading historical data...")
    historical_data = fetch_historical_data()

    if historical_data:
        full_data.extend(historical_data)
        full_data = clean_full_data(full_data)
        print(f"✅ Loaded {len(full_data)} candles")

        global last_price
        with state_lock:
            last_price = float(full_data[-1]['Close'])

        if len(full_data) >= LOOKBACK:
            df = pd.DataFrame(full_data[-LOOKBACK * 2:])
            df = calculate_indicators(df)
            detected, alert_type, alert_idx = check_alert_candle(df)
            if detected is not None:
                forming = df.iloc[-1]
                already_broke = (
                    (alert_type == 'bullish' and
                     float(forming['High']) > float(detected['High']) + ENTRY_BUFFER) or
                    (alert_type == 'bearish' and
                     float(forming['Low']) < float(detected['Low']) - ENTRY_BUFFER)
                )
                if already_broke:
                    print(f"\n⏭️ Initial {alert_type.upper()} alert skipped: "
                          f"breakout already occurred in the current candle.")
                else:
                    with state_lock:
                        alert_candle = {
                            'data': detected,
                            'type': alert_type,
                            'timestamp': int(detected['timestamp']),
                            'candle_index': alert_idx,
                        }
                    print(f"\n🔔 Initial alert candle found: {alert_type.upper()}")
                    print_alert_details(df, detected, alert_type)

    print("\n🔄 Starting real-time trading...")
    print("=" * 80)
    try:
        start_websocket()
    except KeyboardInterrupt:
        pass
    finally:
        print(f"\n📋 Final balance: ${current_balance:.2f} | Total P&L: ${pnl:.4f}")


if __name__ == "__main__":
    main()
