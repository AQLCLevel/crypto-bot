import os
import time
import requests
import pandas as pd
import numpy as np
import ccxt

# ==========================================
# 1. 설정 및 환경 변수 로드
# ==========================================
WEBHOOK_URL = "https://hook.eu2.make.com/k9f390h9688vrm833yjhv01e8354c4i8"

API_KEY = os.getenv("BITGET_API_KEY")
SECRET_KEY = os.getenv("BITGET_SECRET_KEY")
PASSPHRASE = os.getenv("BITGET_PASSPHRASE")

# 멀티코인 대상 목록 및 종목별 최소 안전 주문 수량
TARGET_COINS = [
    {"symbol": "BTC/USDT:USDT", "ticker": "BTC", "size": 0.001},
    {"symbol": "ETH/USDT:USDT", "ticker": "ETH", "size": 0.01},
    {"symbol": "SOL/USDT:USDT", "ticker": "SOL", "size": 0.1}
]

# Bitget CCXT 객체 초기화
exchange = ccxt.bitget({
    'apiKey': API_KEY,
    'secret': SECRET_KEY,
    'password': PASSPHRASE,
    'enableRateLimit': True,
    'options': {
        'defaultType': 'swap'
    }
})

# ==========================================
# 2. 보조지표 계산 함수
# ==========================================
def calculate_indicators(df):
    # RSI (14)
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / (loss + 1e-9)
    df['rsi'] = 100 - (100 / (1 + rs))

    # EMA 20, 50
    df['ema20'] = df['close'].ewm(span=20, adjust=False).mean()
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()

    # Bollinger Bands (20, 2)
    df['bb_mid'] = df['close'].rolling(window=20).mean()
    df['bb_std'] = df['close'].rolling(window=20).std()
    df['bb_upper'] = df['bb_mid'] + (df['bb_std'] * 2.0)
    df['bb_lower'] = df['bb_mid'] - (df['bb_std'] * 2.0)

    # Volume SMA (20)
    df['vol_sma'] = df['volume'].rolling(window=20).mean()
    return df

def fetch_ohlcv(symbol, timeframe, limit=100):
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        return df
    except Exception as e:
        print(f"[{symbol}] {timeframe} 데이터 수신 실패: {e}")
        return None

# ==========================================
# 3. 신호 전송 및 주문 실행 함수
# ==========================================
def send_alert(ticker, tier, action, price, tp, sl, reason):
    payload = {
        "ticker": ticker,
        "tier": tier,
        "action": action,
        "price": round(price, 4),
        "tp": round(tp, 4),
        "sl": round(sl, 4),
        "reason": reason
    }
    try:
        res = requests.post(WEBHOOK_URL, json=payload, timeout=10)
        print(f"Webhook 알림 전송 완료: {ticker} {action} ({tier}) - 응답 {res.status_code}")
    except Exception as e:
        print(f"Webhook 전송 오류: {e}")

def place_bracket_orders(symbol, action, size, price, tp, sl):
    try:
        side = 'buy' if action == 'LONG' else 'sell'
        
        # 1. 시장가 진입 주문
        print(f"[{symbol}] 시장가 {action} 주문 실행 (수량: {size})")
        market_order = exchange.create_order(
            symbol=symbol,
            type='market',
            side=side,
            amount=size
        )
        print(f"[{symbol}] 진입 주문 성공: {market_order.get('id')}")

        # 2. TP / SL 자동 설정 (Bitget 플랜 주문)
        opp_side = 'sell' if action == 'LONG' else 'buy'

        # Take Profit
        exchange.create_order(
            symbol=symbol,
            type='market',
            side=opp_side,
            amount=size,
            params={
                'stopPrice': str(tp),
                'planType': 'profit_plan',
                'triggerType': 'market_price',
                'reduceOnly': True
            }
        )
        # Stop Loss
        exchange.create_order(
            symbol=symbol,
            type='market',
            side=opp_side,
            amount=size,
            params={
                'stopPrice': str(sl),
                'planType': 'loss_plan',
                'triggerType': 'market_price',
                'reduceOnly': True
            }
        )
        print(f"[{symbol}] 익절가({tp}) / 손절가({sl}) 설정 완료")

    except Exception as e:
        print(f"[{symbol}] 주문 실행 실패 (잔고 부족 또는 API 제한): {e}")

# ==========================================
# 4. 개별 코인 분석 및 매매 루프
# ==========================================
def analyze_and_trade(coin_info):
    symbol = coin_info["symbol"]
    ticker = coin_info["ticker"]
    size = coin_info["size"]

    print(f"\n==========================================")
    print(f"[{ticker}] 멀티코인 스캔 시작: {symbol}")
    print(f"==========================================")

    df_15m = fetch_ohlcv(symbol, '15m', 100)
    time.sleep(0.3)
    df_1h = fetch_ohlcv(symbol, '1h', 100)
    time.sleep(0.3)
    df_4h = fetch_ohlcv(symbol, '4h', 100)

    if df_15m is None or df_1h is None or df_4h is None:
        print(f"[{ticker}] 데이터 수신 불완전으로 스캔을 건너뜁니다.")
        return

    df_15m = calculate_indicators(df_15m)
    df_1h = calculate_indicators(df_1h)
    df_4h = calculate_indicators(df_4h)

    curr_15m = df_15m.iloc[-1]
    prev_15m = df_15m.iloc[-2]
    curr_1h = df_1h.iloc[-1]
    curr_4h = df_4h.iloc[-1]

    close = curr_15m['close']

    # --- 1. 스윙 엔진 검증 (4H + 1H + 15M) ---
    swing_signal = None
    # Swing Long
    if (curr_4h['ema20'] > curr_4h['ema50'] and curr_4h['close'] > curr_4h['ema20']) and \
       (curr_1h['close'] > curr_1h['ema20'] and curr_1h['close'] > curr_1h['open']) and \
       (prev_15m['rsi'] <= 48 and curr_15m['rsi'] > 48) and \
       (curr_15m['volume'] > curr_15m['vol_sma'] * 0.95):
        swing_signal = 'LONG'

    # Swing Short
    elif (curr_4h['ema20'] < curr_4h['ema50'] and curr_4h['close'] < curr_4h['ema20']) and \
         (curr_1h['close'] < curr_1h['ema20'] and curr_1h['close'] < curr_1h['open']) and \
         (prev_15m['rsi'] >= 52 and curr_15m['rsi'] < 52) and \
         (curr_15m['volume'] > curr_15m['vol_sma'] * 0.95):
        swing_signal = 'SHORT'

    if swing_signal:
        tp = close * (1 + 0.017) if swing_signal == 'LONG' else close * (1 - 0.017)
        sl = close * (1 - 0.013) if swing_signal == 'LONG' else close * (1 + 0.013)
        reason = f"4H/1H 추세 일치 및 15M RSI {swing_signal} 돌파"
        send_alert(ticker, "Swing", swing_signal, close, tp, sl, reason)
        place_bracket_orders(symbol, swing_signal, size, close, tp, sl)
        return  # 스윙이 발생하면 스캘핑은 건너뜀

    # --- 2. 스캘핑 엔진 검증 (15M) ---
    scalp_signal = None
    # Scalp Long
    if (close > curr_15m['ema50']) and \
       (curr_15m['low'] <= curr_15m['bb_lower'] or curr_15m['rsi'] <= 38) and \
       (close > curr_15m['open']):
        scalp_signal = 'LONG'

    # Scalp Short
    elif (close < curr_15m['ema50']) and \
         (curr_15m['high'] >= curr_15m['bb_upper'] or curr_15m['rsi'] >= 62) and \
         (close < curr_15m['open']):
        scalp_signal = 'SHORT'

    if scalp_signal:
        tp = close * (1 + 0.008) if scalp_signal == 'LONG' else close * (1 - 0.008)
        sl = close * (1 - 0.0075) if scalp_signal == 'LONG' else close * (1 + 0.0075)
        reason = f"EMA50 추세 동조 및 볼밴/RSI {scalp_signal} 반등"
        send_alert(ticker, "Scalp", scalp_signal, close, tp, sl, reason)
        place_bracket_orders(symbol, scalp_signal, size, close, tp, sl)
        return

    print(f"[{ticker}] 현재 진입 조건에 일치하는 신호가 없습니다.")

# ==========================================
# 메인 실행부
# ==========================================
if __name__ == "__main__":
    print("=== 멀티코인 트레이딩 엔진 가동 (BTC, ETH, SOL) ===")
    for coin in TARGET_COINS:
        analyze_and_trade(coin)
        time.sleep(0.5)  # API 과부하 방지 딜레이
    print("\n=== 모든 코인 분석 완료 ===")
