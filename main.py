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
# 2. 보조지표 계산 및 데이터 수신
# ==========================================
def calculate_indicators(df):
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / (loss + 1e-9)
    df['rsi'] = 100 - (100 / (1 + rs))

    df['ema20'] = df['close'].ewm(span=20, adjust=False).mean()
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()

    df['bb_mid'] = df['close'].rolling(window=20).mean()
    df['bb_std'] = df['close'].rolling(window=20).std()
    df['bb_upper'] = df['bb_mid'] + (df['bb_std'] * 2.0)
    df['bb_lower'] = df['bb_mid'] - (df['bb_std'] * 2.0)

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

def has_open_position(symbol):
    """현재 해당 코인의 포지션이 이미 열려있는지 확인 (중복 진입 방지)"""
    try:
        positions = exchange.fetch_positions([symbol])
        for pos in positions:
            if float(pos.get('contracts', 0)) > 0:
                return True
        return False
    except Exception as e:
        print(f"[{symbol}] 포지션 조회 오류: {e}")
        return False

# ==========================================
# 3. 알림 전송 및 브래킷 주문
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
        print(f"[{symbol}] 시장가 {action} 주문 실행 (수량: {size})")
        market_order = exchange.create_order(
            symbol=symbol,
            type='market',
            side=side,
            amount=size
        )
        print(f"[{symbol}] 진입 주문 성공: {market_order.get('id')}")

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
        print(f"[{symbol}] 주문 실행 실패: {e}")

# ==========================================
# 4. 분석 엔진 (직전 마감봉 기준 정밀 판별)
# ==========================================
def analyze_and_trade(coin_info):
    symbol = coin_info["symbol"]
    ticker = coin_info["ticker"]
    size = coin_info["size"]

    print(f"\n[{ticker}] 스캔 시작 ({symbol})")

    # 1. 이미 진입 중인 포지션이 있다면 추가 진입 금지 (중복 방지)
    if has_open_position(symbol):
        print(f"[{ticker}] 이미 실행 중인 포지션이 있어 이번 스캔을 건너뜁니다.")
        return

    df_15m = fetch_ohlcv(symbol, '15m', 100)
    time.sleep(0.3)
    df_1h = fetch_ohlcv(symbol, '1h', 100)
    time.sleep(0.3)
    df_4h = fetch_ohlcv(symbol, '4h', 100)

    if df_15m is None or df_1h is None or df_4h is None:
        return

    df_15m = calculate_indicators(df_15m)
    df_1h = calculate_indicators(df_1h)
    df_4h = calculate_indicators(df_4h)

    # ★ 핵심 수정: iloc[-1]은 미완성 봉이므로, 직전에 완전히 마감된 봉(iloc[-2])을 검사!
    target_15m = df_15m.iloc[-2]  # 방금 확정 마감된 15분봉
    prev_15m = df_15m.iloc[-3]    # 그 이전 15분봉
    curr_1h = df_1h.iloc[-2]      # 마감된 1시간봉
    curr_4h = df_4h.iloc[-2]      # 마감된 4시간봉

    close = target_15m['close']

    # --- 1. 스윙 엔진 검증 ---
    swing_signal = None
    if (curr_4h['ema20'] > curr_4h['ema50'] and curr_4h['close'] > curr_4h['ema20']) and \
       (curr_1h['close'] > curr_1h['ema20'] and curr_1h['close'] > curr_1h['open']) and \
       (prev_15m['rsi'] <= 48 and target_15m['rsi'] > 48) and \
       (target_15m['volume'] > target_15m['vol_sma'] * 0.95):
        swing_signal = 'LONG'

    elif (curr_4h['ema20'] < curr_4h['ema50'] and curr_4h['close'] < curr_4h['ema20']) and \
         (curr_1h['close'] < curr_1h['ema20'] and curr_1h['close'] < curr_1h['open']) and \
         (prev_15m['rsi'] >= 52 and target_15m['rsi'] < 52) and \
         (target_15m['volume'] > target_15m['vol_sma'] * 0.95):
        swing_signal = 'SHORT'

    if swing_signal:
        tp = close * (1 + 0.017) if swing_signal == 'LONG' else close * (1 - 0.017)
        sl = close * (1 - 0.013) if swing_signal == 'LONG' else close * (1 + 0.013)
        reason = f"4H/1H 추세 일치 및 15M RSI {swing_signal} 돌파"
        send_alert(ticker, "Swing", swing_signal, close, tp, sl, reason)
        place_bracket_orders(symbol, swing_signal, size, close, tp, sl)
        return

    # --- 2. 스캘핑 엔진 검증 ---
    scalp_signal = None
    if (close > target_15m['ema50']) and \
       (target_15m['low'] <= target_15m['bb_lower'] or target_15m['rsi'] <= 38) and \
       (close > target_15m['open']):
        scalp_signal = 'LONG'

    elif (close < target_15m['ema50']) and \
         (target_15m['high'] >= target_15m['bb_upper'] or target_15m['rsi'] >= 62) and \
         (close < target_15m['open']):
        scalp_signal = 'SHORT'

    if scalp_signal:
        tp = close * (1 + 0.008) if scalp_signal == 'LONG' else close * (1 - 0.008)
        sl = close * (1 - 0.0075) if scalp_signal == 'LONG' else close * (1 + 0.0075)
        reason = f"EMA50 추세 동조 및 볼밴/RSI {scalp_signal} 반등"
        send_alert(ticker, "Scalp", scalp_signal, close, tp, sl, reason)
        place_bracket_orders(symbol, scalp_signal, size, close, tp, sl)
        return

    print(f"[{ticker}] 마감봉 기준 진입 신호 없음.")

# ==========================================
# 메인 루프
# ==========================================
if __name__ == "__main__":
    print("=== 멀티코인 15분 정밀 동기화 엔진 가동 ===")
    for coin in TARGET_COINS:
        analyze_and_trade(coin)
        time.sleep(0.5)
    print("=== 모든 코인 분석 완료 ===")
