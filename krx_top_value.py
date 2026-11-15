"""KRX 정규장 거래대금 상위 종목을 텔레그램으로 보내는 스크립트.

- 대상: 코스피 + 코스닥 상장 주식 (ETF·ETN·ELW는 KRX 주식 시세에 원래 포함되지 않음)
- 데이터: KRX 정보데이터시스템 [12001] 전종목 시세 (pykrx 경유, KRX 로그인 필요)
- 넥스트레이드(NXT) 거래분은 포함되지 않음

필요한 환경변수
  KRX_ID, KRX_PW              KRX 정보데이터시스템(data.krx.co.kr) 회원 계정
  TELEGRAM_BOT_TOKEN          @BotFather 에게 받은 봇 토큰
  TELEGRAM_CHAT_ID            메시지를 받을 채팅 ID

사용법
  python krx_top_value.py                 # 오늘(한국시간) 기준으로 전송
  python krx_top_value.py --date 20261113 # 특정 일자
  python krx_top_value.py --dry-run       # 전송하지 않고 화면에만 출력
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from zoneinfo import ZoneInfo

import pandas as pd
import requests

# ───────────── 설정 ─────────────
TOP_N = 50                 # 상위 몇 종목을 보낼지
EXCLUDE_SPAC = False       # True 로 바꾸면 스팩(기업인수목적회사) 제외
EXCLUDE_PREFERRED = False  # True 로 바꾸면 우선주 제외 (종목코드 끝자리가 0이 아닌 종목)
# ────────────────────────────────

KST = ZoneInfo("Asia/Seoul")
MARKETS = {"STK": "P", "KSQ": "Q"}  # 코스피 / 코스닥 (코넥스 KNX 는 제외)
TELEGRAM_LIMIT = 4096


def to_number(series: pd.Series) -> pd.Series:
    """'1,234' 같은 문자열 숫자를 숫자로 바꾼다. '-' 나 빈 값은 0."""
    cleaned = series.astype(str).str.replace(",", "", regex=False).str.strip()
    return pd.to_numeric(cleaned, errors="coerce").fillna(0)


def fetch_all_stocks(date: str) -> pd.DataFrame:
    """해당 일자의 코스피·코스닥·코넥스 전종목 시세 원본을 가져온다."""
    # 환경변수를 확인한 뒤에 import 해야 pykrx 가 로그인 정보를 읽는다.
    from pykrx.website.krx.market.core import 전종목시세

    return 전종목시세().fetch(date, "ALL")


def build_ranking(raw: pd.DataFrame, top_n: int = TOP_N) -> pd.DataFrame:
    """원본 시세에서 거래대금 상위 top_n 종목 표를 만든다. 휴장일이면 빈 표."""
    if raw is None or raw.empty:
        return pd.DataFrame()

    df = pd.DataFrame(
        {
            "code": raw["ISU_SRT_CD"].astype(str),
            "name": raw["ISU_ABBRV"].astype(str).str.strip(),
            "market": raw["MKT_ID"].astype(str),
            "close": to_number(raw["TDD_CLSPRC"]),
            "change": to_number(raw["CMPPREVDD_PRC"]),
            "change_pct": to_number(raw["FLUC_RT"]),
            "open": to_number(raw["TDD_OPNPRC"]),
            "high": to_number(raw["TDD_HGPRC"]),
            "low": to_number(raw["TDD_LWPRC"]),
            "volume": to_number(raw["ACC_TRDVOL"]),
            "value": to_number(raw["ACC_TRDVAL"]),
            "mktcap": to_number(raw["MKTCAP"]),
        }
    )
    df = df[df["market"].isin(MARKETS)]
    if EXCLUDE_SPAC:
        df = df[~df["name"].str.contains("스팩", regex=False)]
    if EXCLUDE_PREFERRED:
        df = df[df["code"].str.endswith("0")]

    # 휴장일에는 거래대금이 전부 0 이다.
    if df["value"].sum() <= 0:
        return pd.DataFrame()

    df = df.sort_values("value", ascending=False).head(top_n).reset_index(drop=True)
    df.index += 1
    return df


def format_value(won: float) -> str:
    """거래대금(원)을 '1조 2,345억' / '987억' 형태로."""
    eok = int(round(won / 1e8))
    jo, rest = divmod(eok, 10000)
    if jo:
        return f"{jo}조 {rest:,}억"
    return f"{eok:,}억"


def format_blocks(df: pd.DataFrame, date: str) -> list[str]:
    """머리말 1개 + 종목별 3줄짜리 블록 목록을 만든다."""
    day = dt.datetime.strptime(date, "%Y%m%d").strftime("%Y-%m-%d")
    blocks = [
        f"📊 {day} 거래대금 상위 {len(df)}\n"
        "KRX 정규장 · ETF/ETN 제외 · P=코스피 Q=코스닥"
    ]
    for rank, row in df.iterrows():
        pct = row["change_pct"]
        mark = "🔺" if pct > 0 else ("🔻" if pct < 0 else "➖")
        blocks.append(
            f"{rank}. {row['name']} [{MARKETS[row['market']]}] "
            f"{format_value(row['value'])} {mark}{abs(pct):.2f}%\n"
            f"   종가 {row['close']:,.0f} ({row['change']:+,.0f}) · "
            f"시총 {format_value(row['mktcap'])}\n"
            f"   시 {row['open']:,.0f} 고 {row['high']:,.0f} 저 {row['low']:,.0f} · "
            f"거래량 {row['volume']:,.0f}"
        )
    return blocks


def pack_messages(blocks: list[str], limit: int = TELEGRAM_LIMIT) -> list[str]:
    """텔레그램 글자 수 제한에 맞춰, 종목이 중간에 잘리지 않게 여러 메시지로 묶는다."""
    messages, current = [], ""
    for block in blocks:
        if current and len(current) + len(block) + 2 > limit:
            messages.append(current)
            current = block
        else:
            current = f"{current}\n\n{block}" if current else block
    if current:
        messages.append(current)
    return messages


def send_telegram(messages: list[str]) -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for chunk in messages:
        resp = requests.post(
            url,
            data={"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True},
            timeout=20,
        )
        if not resp.ok:
            raise RuntimeError(f"텔레그램 전송 실패: {resp.status_code} {resp.text}")


def main() -> int:
    parser = argparse.ArgumentParser(description="KRX 거래대금 상위 종목 텔레그램 알림")
    parser.add_argument("--date", help="조회 일자 YYYYMMDD (기본: 오늘, 한국시간)")
    parser.add_argument("--dry-run", action="store_true", help="전송하지 않고 출력만")
    args = parser.parse_args()

    date = args.date or dt.datetime.now(KST).strftime("%Y%m%d")

    required = ["KRX_ID", "KRX_PW"]
    if not args.dry_run:
        required += ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        print(f"환경변수가 없습니다: {', '.join(missing)}", file=sys.stderr)
        return 1

    try:
        ranking = build_ranking(fetch_all_stocks(date))
    except Exception as exc:  # 수집 실패는 조용히 넘기지 않고 알린다.
        error = f"⚠️ {date} 거래대금 순위 수집 실패\n{type(exc).__name__}: {exc}"
        print(error, file=sys.stderr)
        if not args.dry_run:
            send_telegram([error[:TELEGRAM_LIMIT]])
        return 1

    if ranking.empty:
        print(f"{date}: 거래 데이터가 없습니다 (휴장일로 보고 전송하지 않음).")
        return 0

    messages = pack_messages(format_blocks(ranking, date))
    if args.dry_run:
        print("\n\n".join(messages))
    else:
        send_telegram(messages)
        print(f"{date}: {len(ranking)}개 종목 전송 완료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
