import os
import json
import time
import requests
import pandas as pd
import numpy as np
from datetime import datetime

# ========================================================
# ⚙️ 실전 환경 설정
# ========================================================
MAKE_WEBHOOK_URL = "https://hook.us2.make.com/xvbjep83qd9ca0q7abnvxmmgyim2o4uj"
SYMBOL = "BTCUSDT"
STATE_FILE = "signal_state.json"

COOLDOWN_SWING_HOURS = 24
COOLDOWN_SCALP_HOURS = 3

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except:
            return {"last_sent": {}}
    return {"last_sent": {}}

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

def should_send(state, signal_type, action):
    now = time.time()
    last = state.get("last_sent", {}).get(signal_type)
    if not last: return True
    if last.get("action") != action: return True
    cooldown = COOLDOWN_SWING_HOURS if signal_type == "SWING" else COOLDOWN_SCALP_HOURS
    elapsed = (now - last.get("timestamp", 0)) / 3600
    return elapsed >= cooldown

def update_state(state, signal_type, action, price):
    state.setdefault("last_sent", {})[signal_type] = {
        "action": action,
        "price": str(price),
        "timestamp": time.time()
    }
    save_state(state)

def fetch_candles(granularity, limit=100):
    url = f"https://api.bitget.com/api/v2/mix/market/candles?symbol={SYMBOL}&granularity={granularity}&productType=USDT-FUTURES&limit={limit}"
    try:
        res = requests.get(url, timeout=10).json()
        if res.get('code') != '00000': return None
        df = pd.DataFrame(res['data'], columns=['ts', 'open', 'high', 'low', 'close', 'vol', 'quota'])
        df[['open', 'high', 'low', 'close', 'vol']] = df[['open', 'high', 'low', 'close', 'vol']].astype(float)
        return df.iloc[::-1].reset_index(drop=True)
    except:
        return None

def calculate_atr(df, period=14):
    tr = pd.concat([
        df['high'] - df['low'],
        np.abs(df['high'] - df['close'].shift()),
        np.abs(df['low'] - df['close'].shift())
    ], axis=1).max(axis=1)
    return tr.rolling(window=period).mean()

def check_swing_engine():
    df_4h = fetch_candles("4H", 60)
    df_1h = fetch_candles("1H", 100)
    if df_4h is None or df_1h is None: return None

    df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
    df_4h['ema200'] = df_4h['close'].ewm(span=200, adjust=False).mean()
    htf_bullish = df_4h['ema50'].iloc[-1] > df_4h['ema200'].iloc[-1]

    df_1h['atr'] = calculate_atr(df_1h)
    df_1h['prev_high'] = df_1h['high'].shift(2).rolling(24).max()
    df_1h['prev_low'] = df_1h['low'].shift(2).rolling(24).min()
    df_1h['vol_ma'] = df_1h['vol'].rolling(20).mean()

    c = df_1h.iloc[-2]
    current_price = df_1h.iloc[-1]['close']
    current_atr = round(df_1h['atr'].iloc[-1], 2)
    vol_surge = c['vol'] > (df_1h['vol_ma'].iloc[-2] * 1.6)

    if (c['low'] < c['prev_low']) and (c['close'] > c['prev_low']) and (c['close'] > c['open']):
        if vol_surge and htf_bullish:
            sl = round(min(c['low'], current_price - (current_atr * 1.5)), 2)
            tp = round(current_price + ((current_price - sl) * 2.2), 2)
            return {
                "signal_type": "SWING",
                "tier": "TIER 1 (HIGH CONVICTION)",
                "ticker": SYMBOL,
                "action": "BUY (LONG)",
                "price": str(current_price),
                "sl": str(sl),
                "tp": str(tp),
                "reason": "4H Bullish Trend + 24H Liquidity Hunt + 160% Volume Spike"
            }

    if (c['high'] > c['prev_high']) and (c['close'] < c['prev_high']) and (c['close'] < c['open']):
        if vol_surge and not htf_bullish:
            sl = round(max(c['high'], current_price + (current_atr * 1.5)), 2)
            tp = round(current_price - ((sl - current_price) * 2.2), 2)
            return {
                "signal_type": "SWING",
                "tier": "TIER 1 (HIGH CONVICTION)",
                "ticker": SYMBOL,
                "action": "SELL (SHORT)",
                "price": str(current_price),
                "sl": str(sl),
                "tp": str(tp),
                "reason": "4H Bearish Trend + 24H Liquidity Hunt + 160% Volume Absorption"
            }
    return None

def check_scalp_engine():
    df_15m = fetch_candles("15m", 60)
    if df_15m is None: return None

    df_15m['sma20'] = df_15m['close'].rolling(20).mean()
    df_15m['std'] = df_15m['close'].rolling(20).std()
    df_15m['upper_bb'] = df_15m['sma20'] + (df_15m['std'] * 2)
    df_15m['lower_bb'] = df_15m['sma20'] - (df_15m['std'] * 2)

    delta = df_15m['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / loss
    df_15m['rsi'] = 100 - (100 / (1 + rs))

    c = df_15m.iloc[-2]
    current_price = df_15m.iloc[-1]['close']
    rsi_val = round(c['rsi'], 1)

    if (c['low'] < c['lower_bb']) and (c['close'] > c['open']) and (rsi_val < 32):
        tp = round(current_price * 1.012, 2)
        sl = round(current_price * 0.992, 2)
        return {
            "signal_type": "SCALP",
            "tier": "TIER 2 (QUICK SCALP)",
            "ticker": SYMBOL,
            "action": "BUY (LONG)",
            "price": str(current_price),
            "sl": str(sl),
            "tp": str(tp),
            "reason": f"15M BB Oversold Bounce + RSI Rebound ({rsi_val})"
        }

    if (c['high'] > c['upper_bb']) and (c['close'] < c['open']) and (rsi_val > 68):
        tp = round(current_price * 0.988, 2)
        sl = round(current_price * 1.008, 2)
        return {
            "signal_type": "SCALP",
            "tier": "TIER 2 (QUICK SCALP)",
            "ticker": SYMBOL,
            "action": "SELL (SHORT)",
            "price": str(current_price),
            "sl": str(sl),
            "tp": str(tp),
            "reason": f"15M BB Overbought Rejection + RSI Exhaustion ({rsi_val})"
        }
    return None

def run_once():
    now_str = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')
    print(f"[{now_str}] 클라우드 자동 감시 가동...")
    state = load_state()

    swing = check_swing_engine()
    if swing:
        if should_send(state, "SWING", swing["action"]):
            print(f"🚨 [SWING] 포착! 웹훅 전송...")
            requests.post(MAKE_WEBHOOK_URL, json=swing)
            update_state(state, "SWING", swing["action"], swing["price"])
            return

    scalp = check_scalp_engine()
    if scalp:
        if should_send(state, "SCALP", scalp["action"]):
            print(f"⚡ [SCALP] 포착! 웹훅 전송...")
            requests.post(MAKE_WEBHOOK_URL, json=scalp)
            update_state(state, "SCALP", scalp["action"], scalp["price"])
            return

    print("조건 만족 타점 없음 (대기)")

if __name__ == "__main__":
    run_once()
