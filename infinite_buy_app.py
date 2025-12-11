import streamlit as st
import pandas as pd
import yfinance as yf
import os
from datetime import datetime

TRADES_CSV = "trades.csv"

st.set_page_config(
    page_title="무한매수법 V3 오늘 매수 계산기",
    layout="wide"
)


# ─────────────────────────────────────────
# 유틸 함수
# ─────────────────────────────────────────
def get_last_price(ticker: str):
    """yfinance로 최근 종가 가져오기"""
    try:
        data = yf.Ticker(ticker)
        hist = data.history(period="5d")
        if hist.empty:
            return None
        return float(hist["Close"].iloc[-1])
    except Exception:
        return None


def load_trades() -> pd.DataFrame:
    """저장된 매매 내역 읽기"""
    if os.path.exists(TRADES_CSV):
        df = pd.read_csv(TRADES_CSV)
        needed = ["datetime", "ticker", "side", "price", "qty"]
        for col in needed:
            if col not in df.columns:
                df[col] = None
        return df[needed]
    else:
        return pd.DataFrame(columns=["datetime", "ticker", "side", "price", "qty"])


def save_trade_row(row: dict):
    """매매 한 줄 저장"""
    df = load_trades()
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    df.to_csv(TRADES_CSV, index=False)


def get_position_for_ticker(df_trades: pd.DataFrame, ticker: str, cur_price: float):
    """특정 티커에 대한 현재 보유수, 평단 등 계산"""
    df = df_trades[df_trades["ticker"] == ticker].copy()
    if df.empty:
        return {
            "hold_qty": 0,
            "avg_price": 0.0,
            "net_invested": 0.0,
            "market_value": 0.0,
            "unrealized_pl": 0.0,
        }

    df["amount"] = df["price"] * df["qty"]
    buys = df[df["side"] == "BUY"]
    sells = df[df["side"] == "SELL"]

    buy_qty = float(buys["qty"].sum())
    buy_amt = float((buys["price"] * buys["qty"]).sum())
    sell_qty = float(sells["qty"].sum())
    sell_amt = float((sells["price"] * sells["qty"]).sum())

    hold_qty = buy_qty - sell_qty
    avg_price = buy_amt / buy_qty if buy_qty > 0 else 0.0
    net_invested = buy_amt - sell_amt

    if cur_price is not None:
        market_value = hold_qty * cur_price
        unrealized_pl = market_value - net_invested
    else:
        market_value = None
        unrealized_pl = None

    return {
        "hold_qty": int(hold_qty),
        "avg_price": float(avg_price),
        "net_invested": float(net_invested),
        "market_value": float(market_value) if market_value is not None else None,
        "unrealized_pl": float(unrealized_pl) if unrealized_pl is not None else None,
    }


def compute_cycles(df_trades: pd.DataFrame, ticker: str):
    """
    티커별 사이클 계산
    - 포지션이 0 → 0보다 커지는 시점: 사이클 시작
    - 다시 0이 되는 시점: 사이클 종료
    """
    df = df_trades[df_trades["ticker"] == ticker].copy()
    if df.empty:
        return [], None

    df = df.sort_values("datetime")

    cycles = []
    pos = 0
    cycle_start_time = None
    buy_amt = sell_amt = 0.0
    buy_qty_total = sell_qty_total = 0
    buy_trades = 0

    open_cycle = None

    for _, row in df.iterrows():
        side = row["side"]
        qty = int(row["qty"])
        price = float(row["price"])
        amount = price * qty
        dt_str = str(row["datetime"])

        if pos == 0 and side == "BUY":
            # 새 사이클 시작
            cycle_start_time = dt_str
            buy_amt = sell_amt = 0.0
            buy_qty_total = sell_qty_total = 0
            buy_trades = 0

        if cycle_start_time is None:
            # 기록 안 되는 애매한 구간 (초기 SELL 등)
            if side == "BUY":
                pos += qty
            else:
                pos -= qty
            continue

        if side == "BUY":
            pos += qty
            buy_amt += amount
            buy_qty_total += qty
            buy_trades += 1
        else:  # SELL
            pos -= qty
            sell_amt += amount
            sell_qty_total += qty

        if pos == 0:
            # 사이클 종료
            profit = sell_amt - buy_amt
            roi_pct = (profit / buy_amt * 100.0) if buy_amt > 0 else None

            try:
                start_dt = datetime.fromisoformat(cycle_start_time)
                end_dt = datetime.fromisoformat(dt_str)
                duration_days = (end_dt - start_dt).days
            except Exception:
                duration_days = None

            cycles.append(
                {
                    "사이클": len(cycles) + 1,
                    "시작일": cycle_start_time,
                    "종료일": dt_str,
                    "총매수($)": round(buy_amt, 2),
                    "총매도($)": round(sell_amt, 2),
                    "수익($)": round(profit, 2),
                    "수익률(%)": round(roi_pct, 2) if roi_pct is not None else None,
                    "매수횟수": buy_trades,
                    "매수수량(주)": buy_qty_total,
                    "매도수량(주)": sell_qty_total,
                    "기간(일)": duration_days,
                }
            )

            # 초기화
            cycle_start_time = None
            buy_amt = sell_amt = 0.0
            buy_qty_total = sell_qty_total = 0
            buy_trades = 0

    # 루프 끝났는데 포지션 남아있으면 진행 중인 사이클
    if cycle_start_time is not None and pos > 0:
        open_cycle = {
            "start": cycle_start_time,
            "buy_amount": round(buy_amt, 2),
            "buy_qty": buy_qty_total,
            "buy_trades": buy_trades,
            "pos": pos,
        }
    else:
        open_cycle = None

    return cycles, open_cycle


def get_product_type(ticker: str) -> str:
    t = ticker.upper()
    if t == "TQQQ":
        return "TQQQ"
    if t == "SOXL":
        return "SOXL"
    return "OTHER"


def base_target_profit_pct(product_type: str) -> float:
    if product_type == "TQQQ":
        return 15.0
    if product_type == "SOXL":
        return 20.0
    return 15.0  # 기타는 일단 15%


def compute_star_pct(product_type: str, T: int) -> float:
    if product_type == "TQQQ":
        star = 15.0 - 1.5 * T
    elif product_type == "SOXL":
        star = 20.0 - 2.0 * T
    else:
        star = 15.0 - 1.5 * T
    if star < 1.0:
        star = 1.0
    return star


def recommend_next_action(
    hold_qty: int,
    avg_price: float,
    open_cycle: dict,
    current_price: float,
    one_buy_amount: float,
    product_type: str,
):
    """
    오늘 기준 추천 매수안 계산
    - 보유 0 → 새 사이클 1차 매수 (현재가 기준)
    - 보유 >0 → V3 규칙 기반 다음 단계 매수 목표가
    """
    result = {}

    if current_price is None or current_price <= 0:
        result["error"] = "현재가를 가져오지 못했어. 수동으로 넣어줘."
        return result

    one_buy_amount = float(one_buy_amount)

    # 새 사이클 시작 (보유 0 / 진행중 사이클 없음)
    if hold_qty <= 0 or avg_price <= 0 or open_cycle is None:
        qty = int(one_buy_amount // current_price)
        if qty <= 0:
            result["error"] = "1회 매수금이 너무 작아서 1주도 못 사는 가격이야."
            return result

        amount = qty * current_price
        target_pct = base_target_profit_pct(product_type)
        target_sell_price = current_price * (1 + target_pct / 100.0)
        result.update(
            {
                "mode": "NEW_CYCLE",
                "today_price": current_price,
                "next_T": 1,
                "star_pct": None,
                "target_buy_price": current_price,
                "buy_qty": qty,
                "buy_amount": amount,
                "target_sell_price": target_sell_price,
                "target_profit_pct": target_pct,
            }
        )
        return result

    # 진행 중 사이클: 다음 단계 매수
    T_done = int(open_cycle.get("buy_trades", 0))
    next_T = T_done + 1

    star_pct = compute_star_pct(product_type, next_T)
    target_buy_price = avg_price * (1 - star_pct / 100.0)

    qty = int(one_buy_amount // target_buy_price)
    if qty <= 0:
        result["error"] = "1회 매수금이 너무 작아서 다음 단계에서 1주도 못 사."
        return result

    amount = qty * target_buy_price
    tgt_pct = base_target_profit_pct(product_type)
    target_sell_price = avg_price * (1 + tgt_pct / 100.0)

    result.update(
        {
            "mode": "CONTINUE",
            "today_price": current_price,
            "next_T": next_T,
            "star_pct": star_pct,
            "target_buy_price": target_buy_price,
            "buy_qty": qty,
            "buy_amount": amount,
            "target_sell_price": target_sell_price,
            "target_profit_pct": tgt_pct,
        }
    )
    return result


# ─────────────────────────────────────────
# 사이드바
# ─────────────────────────────────────────
with st.sidebar:
    st.header("⚙️ 설정")

    ticker = st.text_input("티커 (예: TQQQ, SOXL, NVDA)", value="TQQQ").upper()

    one_buy_amount = st.number_input(
        "1회 매수금 ($)",
        min_value=10.0,
        value=100.0,
        step=10.0,
    )

    use_live_price = st.checkbox("현재가 자동 가져오기 (yfinance)", value=True)

    manual_price = st.number_input(
        "현재가 수동 입력 ($, 선택)",
        min_value=0.0,
        value=0.0,
        step=0.1,
        format="%.2f",
    )

    run_button = st.button("오늘 매수 계산")


st.title("🧮 무한매수법 V3 오늘 매수 계산기 (정수 주식 / 달러 기준)")

tab_today, tab_trade, tab_cycles = st.tabs(
    ["오늘 매수", "거래 기록", "사이클 통계"]
)

# 공통 데이터
trades_df = load_trades()

live_price = None
if ticker:
    live_price = get_last_price(ticker)


# ─────────────────────────────────────────
# 1) 오늘 매수 탭
# ─────────────────────────────────────────
with tab_today:
    st.header("오늘 매수 제안")

    if not ticker:
        st.info("왼쪽에서 티커를 입력해줘.")
    elif not run_button:
        st.info("왼쪽에서 설정 입력하고 '오늘 매수 계산' 버튼을 눌러.")
    else:
        # 현재가 결정
        cur_price = None
        if use_live_price and live_price is not None:
            cur_price = live_price
        if manual_price > 0:
            cur_price = manual_price

        if cur_price is None or cur_price <= 0:
            st.error("현재가를 알 수 없어. 수동 입력을 해주거나 yfinance 사용 체크해줘.")
        else:
            # 현재 포지션 / 사이클 계산
            pos_info = get_position_for_ticker(trades_df, ticker, cur_price)
            cycles, open_cycle = compute_cycles(trades_df, ticker)
            product_type = get_product_type(ticker)

            hold_qty = pos_info["hold_qty"]
            avg_price = pos_info["avg_price"]
            net_invested = pos_info["net_invested"]

            col_pos, col_target = st.columns(2)

            with col_pos:
                st.subheader("현재 보유 현황")
                st.markdown(f"- 보유수량: **{hold_qty} 주**")
                st.markdown(
                    f"- 평단가: **${avg_price:.2f}**" if avg_price > 0 else "- 평단가: **N/A**"
                )
                st.markdown(f"- 현재가: **${cur_price:.2f}**")

                if net_invested is not None:
                    st.markdown(f"- 순투자금(매수-매도): **${net_invested:,.2f}**")
                if pos_info["market_value"] is not None:
                    st.markdown(f"- 평가금액: **${pos_info['market_value']:,.2f}**")
                if pos_info["unrealized_pl"] is not None:
                    st.markdown(f"- 평가손익: **${pos_info['unrealized_pl']:,.2f}**")

            with col_target:
                st.subheader("사이클 상태")
                if open_cycle is None or hold_qty <= 0:
                    st.markdown("- 진행 중 사이클: **없음 (다음 매수는 새 사이클 1단계)**")
                else:
                    st.markdown("- 진행 중 사이클: **있음**")
                    st.markdown(f"- 매수 시작일: **{open_cycle['start']}**")
                    st.markdown(f"- 지금까지 매수 횟수: **{open_cycle['buy_trades']} 회**")
                    st.markdown(f"- 지금까지 매수수량: **{open_cycle['buy_qty']} 주**")
                    st.markdown(f"- 현재 포지션: **{open_cycle['pos']} 주**")

            rec = recommend_next_action(
                hold_qty=hold_qty,
                avg_price=avg_price,
                open_cycle=open_cycle,
                current_price=cur_price,
                one_buy_amount=one_buy_amount,
                product_type=product_type,
            )

            st.markdown("---")
            st.subheader("📌 오늘 기준 추천 매수안")

            if "error" in rec:
                st.error(rec["error"])
            else:
                mode = rec["mode"]
                if mode == "NEW_CYCLE":
                    st.markdown("**새 사이클 1단계 매수 (임의 진입)**")
                    st.markdown(f"- 기준 가격(현재가): **${rec['today_price']:.2f}**")
                    st.markdown(
                        f"🟢 **매수수량:** `{rec['buy_qty']} 주`"
                    )
                    st.markdown(
                        f"💰 **매수금액:** `${rec['buy_amount']:,.2f}`"
                    )
                    st.markdown(
                        f"- 목표 수익률: **{rec['target_profit_pct']:.1f}%** "
                        f"(대략 매도가: **${rec['target_sell_price']:.2f}** 부근)"
                    )
                    st.caption(
                        "※ 이 단계는 네가 편한 타이밍에 지정가/시장가/LOC 중 골라서 들어가면 돼."
                    )

                else:  # CONTINUE
                    st.markdown(
                        f"**진행 중 사이클 – 다음 T={rec['next_T']} 단계 매수**"
                    )
                    st.markdown(
                        f"- 별% (평단 기준 하락폭): **{rec['star_pct']:.2f}%**"
                    )
                    st.markdown(
                        f"- 다음 매수 목표가: **${rec['target_buy_price']:.2f}**"
                    )
                    st.markdown(
                        f"🟢 **매수수량:** `{rec['buy_qty']} 주`"
                    )
                    st.markdown(
                        f"💰 **매수금액:** `${rec['buy_amount']:,.2f}`"
                    )
                    st.markdown(
                        f"- 현재 평단 기준 목표 매도가(대략): "
                        f"**평단 × (1 + {rec['target_profit_pct']:.1f}%) ≒ ${rec['target_sell_price']:.2f}**"
                    )
                    st.caption(
                        "※ 실전에서는 이 매수 목표가로 지정가/LOC 주문 걸어두고, "
                        "매도는 평단 기준으로 따로 관리해도 돼."
                    )

            # ── 오늘 매도 가이드 (전량 기준) ─────────────────
            if hold_qty > 0 and avg_price > 0:
                st.markdown("---")
                st.subheader("📌 오늘 매도 가이드 (전량 기준)")

                sell_target_pct = base_target_profit_pct(product_type)
                target_sell_price = avg_price * (1 + sell_target_pct / 100.0)
                target_sell_amount = hold_qty * target_sell_price
                current_full_sell = hold_qty * cur_price
                if net_invested is not None:
                    current_realized_if_sell = current_full_sell - net_invested
                else:
                    current_realized_if_sell = None

                st.markdown(
                    f"- 권장 목표 수익률: **{sell_target_pct:.1f}%**"
                )
                st.markdown(
                    f"- 목표 매도가(평단 기준): **${target_sell_price:.2f}**"
                )
                st.markdown(
                    f"- 목표가에서 전량 매도 시 수익(대략): **${target_sell_amount - net_invested:,.2f}**"
                    if net_invested is not None
                    else "- 목표가 기준 수익은 순투자금 정보가 필요해."
                )

                st.markdown(
                    f"- 지금 당장 전량 매도 시(현재가 기준): **${current_full_sell:,.2f} 수취**"
                )
                if current_realized_if_sell is not None:
                    st.markdown(
                        f"  ↳ 현재 전량 매도 시 실현손익: **${current_realized_if_sell:,.2f}**"
                    )

                st.caption(
                    "※ 실제로 삼성증권에서 전량 매도 후, 여기 '거래 기록' 탭에 SELL를 입력하면 "
                    "보유수량이 0이 되면서 해당 구간이 한 사이클로 기록돼."
                )


# ─────────────────────────────────────────
# 2) 거래 기록 탭
# ─────────────────────────────────────────
with tab_trade:
    st.header("거래 기록 입력")

    with st.form("trade_form"):
        default_ticker = ticker if ticker else ""
        trade_ticker = st.text_input("티커", value=default_ticker)

        side_label = st.selectbox("매수/매도", ["매수", "매도"])

        default_price = live_price if (live_price is not None) else 0.0
        price_input = st.number_input(
            "체결가 ($)",
            min_value=0.0,
            value=float(default_price),
            step=0.01,
            format="%.2f",
        )

        qty_input = st.number_input(
            "수량(주)",
            min_value=0,
            value=0,
            step=1,
        )

        submit_trade = st.form_submit_button("기록 저장")

    if submit_trade:
        if trade_ticker.strip() == "" or price_input <= 0 or qty_input <= 0:
            st.error("티커 / 체결가 / 수량을 제대로 입력해줘.")
        else:
            row = {
                "datetime": datetime.now().isoformat(timespec="seconds"),
                "ticker": trade_ticker.strip().upper(),
                "side": "BUY" if side_label == "매수" else "SELL",
                "price": float(price_input),
                "qty": int(qty_input),
            }
            save_trade_row(row)
            st.success("거래 기록 저장 완료!")
            trades_df = load_trades()

    st.subheader("전체 거래 내역")
    if trades_df.empty:
        st.info("아직 저장된 거래가 없어.")
    else:
        st.dataframe(
            trades_df.sort_values("datetime", ascending=False),
            use_container_width=True,
        )


# ─────────────────────────────────────────
# 3) 사이클 통계 탭
# ─────────────────────────────────────────
with tab_cycles:
    st.header("사이클 통계")

    if trades_df.empty or not ticker:
        st.info("티커와 거래 기록이 있어야 사이클 통계를 낼 수 있어.")
    else:
        cycles, open_cycle = compute_cycles(trades_df, ticker)

        if not cycles:
            st.info("완전히 종료된 사이클이 아직 없어.")
        else:
            st.subheader(f"{ticker} 종료된 사이클 목록")
            df_cycles = pd.DataFrame(cycles)
            st.dataframe(df_cycles, use_container_width=True)

            total_profit = df_cycles["수익($)"].sum()
            valid_roi = df_cycles["수익률(%)"].dropna()
            avg_roi = valid_roi.mean() if not valid_roi.empty else None

            st.markdown(f"- 누적 실현수익: **${total_profit:,.2f}**")
            if avg_roi is not None:
                st.markdown(f"- 사이클당 평균 수익률: **{avg_roi:.2f}%**")

            st.caption(
                "※ 사이클은 보유수량이 0이 되는 시점마다 하나씩 끊어져서 계산돼."
            )

        if open_cycle is not None:
            st.markdown("---")
            st.subheader("진행 중인 사이클 개요")
            st.markdown(f"- 시작일: **{open_cycle['start']}**")
            st.markdown(f"- 매수횟수: **{open_cycle['buy_trades']} 회**")
            st.markdown(f"- 매수수량: **{open_cycle['buy_qty']} 주**")
            st.markdown(f"- 현재 포지션: **{open_cycle['pos']} 주**")
