import os
import requests
import pandas as pd
import numpy as np
import ccxt

# ==========================================
# 1. 환경 설정 및 거래소 초기화
# ==========================================
WEBHOOK_URL = "https://hook.eu2.make.com/k9f390h9688vrm833yjhv01e8354c4i8"
SYMBOL = "BTC/USDT:USDT"

API_KEY = os.environ.get("BITGET_API_KEY")
SECRET_KEY = os.environ.get("BITGET_SECRET_KEY")
PASSPHRASE = os.environ.get("BITGET_PASSPHRASE")

exchange = ccxt.bitget({
    'apiKey': API_KEY or '',
    'secret': SECRET_KEY or '',
    'password': PASSPHRASE or '',
    'options': {'defaultType': 'swap'}
})

if API_KEY and SECRET_KEY and PASSPHRASE:
    print("[시스템] 비트겟 API 주문 권한 활성화 완료")
else:
    print("[알림] API 키 없음: 시그널 감지 및 자동 기록만 실행됩니다.")

# ==========================================
# 2. 비트겟 자동 주문 실행 함수 (TP/SL 포함)
# ==========================================
def execute_trade(side, entry_price, sl_price, tp_price):
    if not (API_KEY and SECRET_KEY and PASSPHRASE):
        print("[주문 건너뜀] API 키가 설정되지 않았습니다.")
        return

    try:
        try:
            exchange.set_leverage(3, SYMBOL)
        except Exception:
            pass

        order_amount = 0.001
        print(f"\n[주문 시도] {side.upper()} | 수량: {order_amount} BTC | 목표가: {tp_price} | 손절가: {sl_price}")

        order = exchange.create_order(
            symbol=SYMBOL,
            type='market',
            side='buy' if side == 'LONG' else 'sell',
            amount=order_amount
        )
        print(f"[주문 성공] 진입 완료: Order ID {order.get('id')}")

        close_side = 'sell' if side == 'LONG' else 'buy'
        
        # 손절 주문
        try:
            exchange.create_order(
                symbol=SYMBOL,
                type='market',
                side=close_side,
                amount=order_amount,
                params={'stopLossPrice': str(sl_price)}
            )
            print(f"[안전장치] 손절가(SL) 설정 완료: {sl_price}")
        except Exception as e:
            print(f"[SL 설정 안내]: {e}")

        # 익절 주문
        try:
            exchange.create_order(
                symbol=SYMBOL,
                type='market',
                side=close_side,
                amount=order_amount,
                params={'takeProfitPrice': str(tp_price)}
            )
            print(f"[안전장치] 목표가(TP) 설정 완료: {tp_price}")
        except Exception as e:
            print(f"[TP 설정 안내]: {e}")

    except Exception as e:
        print(f"[주문 실패 - 계좌 잔고 확인 필요]: {e}")

# ==========================================
# 3. 비트겟 시세 데이터 수집 및 지표 계산
# ==========================================
def get_candle_data(timeframe, limit=80):
    try:
        ohlcv = exchange.fetch_ohlcv(SYMBOL, timeframe=timeframe, limit=limit)
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = df[col].astype(float)
        return df
    except Exception as e:
        print(f"[데이터 수집 오류 ({timeframe})]: {e}")
        return pd.DataFrame()

def calculate_rsi(series, period=14):
    delta = series.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / (loss + 1e-10)
    return 100 - (100 / (1 + rs))

def calculate_bollinger_bands(series, period=20, std_dev=2):
    sma = series.rolling(window=period).mean()
    std = series.rolling(window=period).std()
    upper = sma + (std * std_dev)
    lower = sma - (std * std_dev)
    return upper, lower

# ==========================================
# 4. v11 골든 마스터 듀얼 엔진 로직
# ==========================================
def run_dual_engine():
    print("[엔진 가동] 비트겟 시장 데이터 정밀 분석 중...")
    df_4h = get_candle_data('4h', 80)
    df_1h = get_candle_data('1h', 50)
    df_15m = get_candle_data('15m', 80)

    if df_4h.empty or df_1h.empty or df_15m.empty:
        print("[오류] 비트겟 캔들 데이터를 불러오지 못했습니다.")
        return

    btc_price = df_15m['close'].iloc[-1]
    btc_open = df_15m['open'].iloc[-1]
    btc_low = df_15m['low'].iloc[-1]
    btc_high = df_15m['high'].iloc[-1]
    print(f"[현재 비트겟 시세] BTC: ${btc_price:,.1f}")

    # --- [15M 지표 계산: 스캘핑용] ---
    df_15m['ema_50'] = df_15m['close'].ewm(span=50, adjust=False).mean()
    df_15m['upper_bb'], df_15m['lower_bb'] = calculate_bollinger_bands(df_15m['close'])
    df_15m['rsi'] = calculate_rsi(df_15m['close'])
    
    ema_50_15m = df_15m['ema_50'].iloc[-1]
    upper_bb_15m = df_15m['upper_bb'].iloc[-1]
    lower_bb_15m = df_15m['lower_bb'].iloc[-1]
    rsi_15m = df_15m['rsi'].iloc[-1]

    # --- [4H/1H 지표 계산: 스윙용] ---
    df_4h['ema_20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
    df_4h['ema_50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
    macro_bull = (df_4h['ema_20'].iloc[-1] > df_4h['ema_50'].iloc[-1]) and (df_4h['close'].iloc[-1] > df_4h['ema_20'].iloc[-1])
    macro_bear = (df_4h['ema_20'].iloc[-1] < df_4h['ema_50'].iloc[-1]) and (df_4h['close'].iloc[-1] < df_4h['ema_20'].iloc[-1])

    df_1h['ema_20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
    c_1h, o_1h, l_1h, h_1h, ema_1h = df_1h['close'].iloc[-1], df_1h['open'].iloc[-1], df_1h['low'].iloc[-1], df_1h['high'].iloc[-1], df_1h['ema_20'].iloc[-1]
    
    swing_pullback_bull = (l_1h <= ema_1h) and (c_1h > ema_1h) and (c_1h > o_1h)
    swing_pullback_bear = (h_1h >= ema_1h) and (c_1h < ema_1h) and (c_1h < o_1h)

    # 거래량 필터
    vol_ma_20 = df_15m['volume'].rolling(20).mean().iloc[-1]
    vol_confirmed = df_15m['volume'].iloc[-1] > (vol_ma_20 * 0.95)

    signal = None

    # [1] ⚡ 스캘핑 조건 검사 (v11: 고빈도 + 고승률 60.1%)
    # TP: +0.8%, SL: -0.75%
    if (btc_price > ema_50_15m) and (btc_low <= lower_bb_15m or rsi_15m <= 38) and (btc_price > btc_open):
        signal = {
            "tier": "⚡ SCALP",
            "action": "BUY (LONG)",
            "price": round(btc_price, 1),
            "tp": round(btc_price * 1.008, 1),
            "sl": round(btc_price * 0.9925, 1),
            "reason": f"15M EMA50 지지 + BB하단/RSI({rsi_15m:.1f}) 반등 양봉"
        }
    elif (btc_price < ema_50_15m) and (btc_high >= upper_bb_15m or rsi_15m >= 62) and (btc_price < btc_open):
        signal = {
            "tier": "⚡ SCALP",
            "action": "SELL (SHORT)",
            "price": round(btc_price, 1),
            "tp": round(btc_price * 0.992, 1),
            "sl": round(btc_price * 1.0075, 1),
            "reason": f"15M EMA50 저항 + BB상단/RSI({rsi_15m:.1f}) 반등 음봉"
        }

    # [2] 🌊 스윙 조건 검사 (v11: 4H 대추세 + 1H 거래량 반등 / 승률 55.1%)
    # TP: +1.7%, SL: -1.3%
    if not signal:
        rsi_prev = df_15m['rsi'].iloc[-2]
        if macro_bull and swing_pullback_bull and (rsi_prev <= 48 and rsi_15m > 48) and vol_confirmed:
            signal = {
                "tier": "🌊 SWING",
                "action": "BUY (LONG)",
                "price": round(btc_price, 1),
                "tp": round(btc_price * 1.017, 1),
                "sl": round(btc_price * 0.987, 1),
                "reason": "4H 정배열 대추세 + 1H 20선 거래량 양봉 지지 반등"
            }
        elif macro_bear and swing_pullback_bear and (rsi_prev >= 52 and rsi_15m < 52) and vol_confirmed:
            signal = {
                "tier": "🌊 SWING",
                "action": "SELL (SHORT)",
                "price": round(btc_price, 1),
                "tp": round(btc_price * 0.983, 1),
                "sl": round(btc_price * 1.013, 1),
                "reason": "4H 역배열 대추세 + 1H 20선 거래량 음봉 저항 반등"
            }

    # ==========================================
    # 5. 실행 결과 발송 및 거래소 주문
    # ==========================================
    if signal:
        print(f"\n[신호 포착!] {signal['tier']} -> {signal['action']}")
        
        # 1) Make.com 웹훅 전송 (텔레그램 알림 + 구글 시트 자동 기록)
        payload = {
            "ticker": "BTCUSDT.P",
            "tier": signal["tier"],
            "action": signal["action"],
            "price": signal["price"],
            "tp": signal["tp"],
            "sl": signal["sl"],
            "reason": signal["reason"]
        }
        try:
            requests.post(WEBHOOK_URL, json=payload, timeout=10)
            print("[웹훅 전송 성공] 텔레그램 및 구글 시트로 전송되었습니다.")
        except Exception as e:
            print(f"[웹훅 전송 실패]: {e}")

        # 2) 비트겟 자동 주문 실행
        side_type = "LONG" if "BUY" in signal["action"] else "SHORT"
        execute_trade(
            side=side_type,
            entry_price=signal["price"],
            sl_price=signal["sl"],
            tp_price=signal["tp"]
        )

    else:
        print("[조건 미충족] 현재 진입할 수 있는 시그널이 없습니다. (정상 대기 중)")

if __name__ == "__main__":
    run_dual_engine()
