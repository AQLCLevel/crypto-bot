import os
import requests
import pandas as pd
import numpy as np
import ccxt

# ==========================================
# 1. 환경 설정 및 거래소 초기화
# ==========================================
WEBHOOK_URL = "https://hook.eu2.make.com/k9f390h9688vrm833yjhv01e8354c4i8"
SYMBOL = "BTC/USDT:USDT"  # 비트겟 무기한 선물 티커

# 깃허브 Secrets에서 키 불러오기
API_KEY = os.environ.get("BITGET_API_KEY")
SECRET_KEY = os.environ.get("BITGET_SECRET_KEY")
PASSPHRASE = os.environ.get("BITGET_PASSPHRASE")

# 비트겟 객체 생성 (데이터 조회 및 주문용)
exchange = ccxt.bitget({
    'apiKey': API_KEY or '',
    'secret': SECRET_KEY or '',
    'password': PASSPHRASE or '',
    'options': {'defaultType': 'swap'}  # USDT 선물
})

if API_KEY and SECRET_KEY and PASSPHRASE:
    print("[시스템] 비트겟 API 주문 권한 활성화 완료")
else:
    print("[알림] API 키 없음: 시그널 감지만 실행됩니다.")

# ==========================================
# 2. 비트겟 자동 주문 실행 함수
# ==========================================
def execute_trade(side, entry_price, sl_price, tp_price):
    """신호 발생 시 비트겟 선물 시장가 진입 및 TP/SL 주문"""
    if not (API_KEY and SECRET_KEY and PASSPHRASE):
        print("[주문 건너뜀] API 키가 설정되지 않았습니다.")
        return

    try:
        # 레버리지 3배 설정
        try:
            exchange.set_leverage(3, SYMBOL)
        except Exception:
            pass

        order_amount = 0.001  # 최소 주문 단위 (0.001 BTC)
        print(f"\n[주문 시도] {side.upper()} | 수량: {order_amount} BTC | 목표가: {tp_price} | 손절가: {sl_price}")

        # 포지션 진입 (시장가)
        order = exchange.create_order(
            symbol=SYMBOL,
            type='market',
            side='buy' if side == 'LONG' else 'sell',
            amount=order_amount
        )
        print(f"[주문 성공] 진입 완료: Order ID {order.get('id')}")

        close_side = 'sell' if side == 'LONG' else 'buy'
        
        # 손절(Stop Loss) 트리거 주문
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

        # 익절(Take Profit) 트리거 주문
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
def get_candle_data(timeframe, limit=50):
    """바이낸스 차단 우회를 위해 비트겟 공식 API에서 직접 캔들 수집"""
    try:
        ohlcv = exchange.fetch_ohlcv(SYMBOL, timeframe=timeframe, limit=limit)
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['close'] = df['close'].astype(float)
        df['high'] = df['high'].astype(float)
        df['low'] = df['low'].astype(float)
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
# 4. 시그널 엔진 실행 로직
# ==========================================
def run_dual_engine():
    print("[엔진 가동] 비트겟 시장 데이터 수집 중...")
    df_4h = get_candle_data('4h', 50)
    df_1h = get_candle_data('1h', 50)
    df_15m = get_candle_data('15m', 50)

    # 데이터 정상 수집 여부 검증
    if df_4h.empty or df_1h.empty or df_15m.empty:
        print("[오류] 비트겟 캔들 데이터를 불러오지 못했습니다. 잠시 후 재시도합니다.")
        return

    btc_price = df_15m['close'].iloc[-1]
    print(f"[현재 비트겟 시세] BTC: ${btc_price:,.1f}")

    df_15m['upper_bb'], df_15m['lower_bb'] = calculate_bollinger_bands(df_15m['close'])
    df_15m['rsi'] = calculate_rsi(df_15m['close'])

    rsi_15m = df_15m['rsi'].iloc[-1]
    upper_bb_15m = df_15m['upper_bb'].iloc[-1]
    lower_bb_15m = df_15m['lower_bb'].iloc[-1]

    sma_20_4h = df_4h['close'].rolling(20).mean().iloc[-1]
    trend_4h = "BULL" if df_4h['close'].iloc[-1] > sma_20_4h else "BEAR"

    signal = None

    # [엔진 1] 15M 단타 역추세 전략
    if btc_price <= lower_bb_15m and rsi_15m <= 30:
        signal = {
            "engine": "15M Scalp (BB/RSI)",
            "side": "LONG",
            "entry": round(btc_price, 1),
            "tp": round(btc_price * 1.012, 1),  # +1.2% 익절
            "sl": round(btc_price * 0.994, 1),  # -0.6% 손절
            "desc": f"15M 과매도 (RSI: {rsi_15m:.1f}, BB 하단 터치)"
        }
    elif btc_price >= upper_bb_15m and rsi_15m >= 70:
        signal = {
            "engine": "15M Scalp (BB/RSI)",
            "side": "SHORT",
            "entry": round(btc_price, 1),
            "tp": round(btc_price * 0.988, 1),  # +1.2% 익절
            "sl": round(btc_price * 1.006, 1),  # -0.6% 손절
            "desc": f"15M 과매수 (RSI: {rsi_15m:.1f}, BB 상단 터치)"
        }

    # [엔진 2] 4H/1H 스윙 추세추종 전략 (15M 신호가 없을 때)
    if not signal:
        ema_20_1h = df_1h['close'].ewm(span=20).mean().iloc[-1]
        if trend_4h == "BULL" and df_1h['close'].iloc[-1] > ema_20_1h and rsi_15m > 50:
            signal = {
                "engine": "4H/1H Trend Swing",
                "side": "LONG",
                "entry": round(btc_price, 1),
                "tp": round(btc_price * 1.03, 1),  # +3% 익절
                "sl": round(btc_price * 0.985, 1),  # -1.5% 손절
                "desc": "4H 상승 추세 + 1H EMA20 지지 확인"
            }
        elif trend_4h == "BEAR" and df_1h['close'].iloc[-1] < ema_20_1h and rsi_15m < 50:
            signal = {
                "engine": "4H/1H Trend Swing",
                "side": "SHORT",
                "entry": round(btc_price, 1),
                "tp": round(btc_price * 0.97, 1),  # +3% 익절
                "sl": round(btc_price * 1.015, 1),  # -1.5% 손절
                "desc": "4H 하락 추세 + 1H EMA20 저항 확인"
            }

    # ==========================================
    # 5. 실행 결과 발송 및 거래소 주문
    # ==========================================
    if signal:
        print(f"\n[신호 포착!] {signal['engine']} -> {signal['side']}")
        
        # 1) Make.com 웹훅 전송
        payload = {
            "status": "SIGNAL_DETECTED",
            "engine": signal["engine"],
            "side": signal["side"],
            "entry_price": signal["entry"],
            "tp_price": signal["tp"],
            "sl_price": signal["sl"],
            "reason": signal["desc"]
        }
        try:
            requests.post(WEBHOOK_URL, json=payload, timeout=10)
            print("[웹훅 전송 성공] 텔레그램으로 시그널을 보냈습니다.")
        except Exception as e:
            print(f"[웹훅 전송 실패]: {e}")

        # 2) 비트겟 거래소 자동 주문 실행
        execute_trade(
            side=signal["side"],
            entry_price=signal["entry"],
            sl_price=signal["sl"],
            tp_price=signal["tp"]
        )

    else:
        print("[조건 미충족] 현재 진입할 수 있는 시그널이 없습니다. (정상 대기 중)")

if __name__ == "__main__":
    run_dual_engine()
