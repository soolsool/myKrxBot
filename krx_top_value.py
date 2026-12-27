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
import html
import os
import re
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
MARKETS = {"STK": "코스피", "KSQ": "코스닥"}  # 코넥스(KNX)는 제외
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


def build_ranking(raw: pd.DataFrame) -> pd.DataFrame:
    """원본 시세에서 전 종목 거래대금 순위표(1위부터)를 만든다. 휴장일이면 빈 표."""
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
            "volume": to_number(raw["ACC_TRDVOL"]),
            "value": to_number(raw["ACC_TRDVAL"]),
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

    df = df.sort_values("value", ascending=False).reset_index(drop=True)
    df.index += 1
    return df


def format_value(won: float) -> str:
    """거래대금(원)을 '1조 2,345억' / '987억' 형태로."""
    eok = int(round(won / 1e8))
    jo, rest = divmod(eok, 10000)
    if jo:
        return f"{jo}조 {rest:,}억"
    return f"{eok:,}억"


def format_volume(shares: float) -> str:
    """거래량(주)을 '322만주' 처럼 짧게. 1만주 미만은 그대로."""
    if shares >= 10000:
        return f"{shares / 1e4:,.0f}만주"
    return f"{shares:,.0f}주"


def short_date(date: str) -> str:
    return dt.datetime.strptime(date, "%Y%m%d").strftime("%m-%d")


def rank_mark(rank: int, code: str, prev_full: pd.DataFrame | None) -> str:
    """종목명 옆에 붙일 순위 변동 표시. 변동이 없거나 비교 자료가 없으면 빈 문자열."""
    if prev_full is None or prev_full.empty:
        return ""
    match = prev_full.index[prev_full["code"] == code]
    if len(match) == 0 or prev_full.loc[match[0], "value"] <= 0 or match[0] > TOP_N:
        return " 🆕"
    diff = match[0] - rank
    if diff > 0:
        return f" ↑{diff}"
    if diff < 0:
        return f" ↓{-diff}"
    return ""


def format_blocks(
    top: pd.DataFrame, date: str, prev_full: pd.DataFrame | None = None, prev_date: str = ""
) -> list[str]:
    """머리말 1개 + 종목별 3줄짜리 블록 목록을 만든다 (텔레그램 HTML 서식)."""
    day = dt.datetime.strptime(date, "%Y%m%d").strftime("%Y-%m-%d")
    header = f"📊 <b>{day} 거래대금 상위 {len(top)}</b>\nKRX 정규장 · ETF/ETN 제외"
    if prev_date:
        header += f"\n↑↓ 전 영업일({short_date(prev_date)}) 대비 순위 변동 · 🆕 신규 진입"
    blocks = [header]
    for rank, row in top.iterrows():
        pct = row["change_pct"]
        if pct > 0:
            price = f"🔺{abs(row['change']):,.0f} (+{pct:.2f}%)"
        elif pct < 0:
            price = f"🔻{abs(row['change']):,.0f} ({pct:.2f}%)"
        else:
            price = "➖ 보합"
        blocks.append(
            f"<b>{rank}. {html.escape(row['name'])}</b>{rank_mark(rank, row['code'], prev_full)}\n"
            f"거래대금 <b>{format_value(row['value'])}</b> · 거래량 {format_volume(row['volume'])}\n"
            f"종가 {row['close']:,.0f} {price}"
        )
    return blocks


def find_previous_ranking(date: str, max_days: int = 10) -> tuple[str, pd.DataFrame]:
    """date 직전 영업일의 전 종목 순위표를 찾는다. 못 찾으면 ('', 빈 표)."""
    day = dt.datetime.strptime(date, "%Y%m%d")
    for _ in range(max_days):
        day -= dt.timedelta(days=1)
        if day.weekday() >= 5:  # 토·일
            continue
        candidate = day.strftime("%Y%m%d")
        ranking = build_ranking(fetch_all_stocks(candidate))
        if not ranking.empty:
            return candidate, ranking
    return "", pd.DataFrame()


def value_change(today: float, prev: float) -> str:
    """전일 대비 거래대금 증감률 문구."""
    if prev <= 0:
        return ""
    return f" · 거래대금 {(today / prev - 1) * 100:+,.0f}%"


def format_in_out_blocks(
    full: pd.DataFrame, prev_full: pd.DataFrame, date: str, prev_date: str
) -> list[str]:
    """상위 TOP_N 에 새로 들어온 종목과 빠진 종목만 정리한 메시지 블록. 없으면 빈 목록."""
    today_rank = {code: rank for rank, code in full["code"].items()}
    prev_rank = {code: rank for rank, code in prev_full["code"].items()}
    prev_value = dict(zip(prev_full["code"], prev_full["value"]))
    today_value = dict(zip(full["code"], full["value"]))

    entered = []
    for rank, row in full.head(TOP_N).iterrows():
        code, name = row["code"], html.escape(row["name"])
        before = prev_rank.get(code)
        if before is None or prev_value.get(code, 0) <= 0:
            entered.append(f"{rank}위 <b>{name}</b> (전일 거래 없음)")
        elif before > TOP_N:
            change = value_change(row["value"], prev_value[code])
            entered.append(f"{rank}위 <b>{name}</b> (전일 {before}위){change}")

    dropped = []
    for before, row in prev_full.head(TOP_N).iterrows():
        code = row["code"]
        now = today_rank.get(code)
        if now is not None and now <= TOP_N:
            continue
        name = html.escape(row["name"])
        if now is None or today_value.get(code, 0) <= 0:
            dropped.append(f"<b>{name}</b> 전일 {before}위 → 거래 없음")
        else:
            change = value_change(today_value[code], row["value"])
            dropped.append(f"<b>{name}</b> 전일 {before}위 → {now}위{change}")

    if not entered and not dropped:
        return []
    blocks = [
        f"🔄 <b>상위 {TOP_N} 신규 진입 · 이탈</b>\n"
        f"{short_date(prev_date)} → {short_date(date)}"
    ]
    if entered:
        blocks.append(f"🆕 <b>신규 진입 {len(entered)}종목</b>\n" + "\n".join(entered))
    if dropped:
        blocks.append(f"👋 <b>이탈 {len(dropped)}종목</b>\n" + "\n".join(dropped))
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
            data={
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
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
        full = build_ranking(fetch_all_stocks(date))
    except Exception as exc:  # 수집 실패는 조용히 넘기지 않고 알린다.
        error = f"⚠️ {date} 거래대금 순위 수집 실패\n{type(exc).__name__}: {exc}"
        print(error, file=sys.stderr)
        if not args.dry_run:
            send_telegram([html.escape(error[:3000])])
        return 1

    if full.empty:
        print(f"{date}: 거래 데이터가 없습니다 (휴장일로 보고 전송하지 않음).")
        return 0

    saved_texts: list[str] = []

    def deliver(blocks: list[str]) -> None:
        messages = pack_messages(blocks)
        plain = html.unescape(re.sub(r"</?b>", "", "\n\n".join(messages)))
        print(plain, end="\n\n")
        saved_texts.append(plain)
        if not args.dry_run:
            send_telegram(messages)

    def save_daily_file() -> None:
        # Muse 가 GitHub 에서 읽어 분석할 수 있도록 순위 텍스트를 파일로도 남긴다.
        if not saved_texts:
            return
        os.makedirs("daily", exist_ok=True)
        path = os.path.join("daily", f"{date}.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n\n".join(saved_texts) + "\n")
        print(f"{date}: {path} 저장 완료")

    # 직전 영업일 자료 (순위 변동 표시용). 실패해도 순위 자체는 보낸다.
    prev_date, prev_full, prev_error = "", pd.DataFrame(), ""
    try:
        prev_date, prev_full = find_previous_ranking(date)
        if prev_full.empty:
            prev_error = "직전 영업일 데이터를 찾지 못했습니다."
    except Exception as exc:
        prev_error = f"{type(exc).__name__}: {exc}"

    # 1) 전체 순위 (순위 변동은 종목명 옆에 표시)
    top = full.head(TOP_N)
    deliver(format_blocks(top, date, prev_full, prev_date))
    print(f"{date}: 상위 {len(top)}개 종목 전송 완료")

    # 2) 신규 진입 · 이탈 종목만 별도 메시지
    if prev_error:
        print(f"순위 변동 비교 실패: {prev_error}", file=sys.stderr)
        notice = f"⚠️ 전 영업일 비교 자료를 받지 못해 순위 변동은 생략했습니다.\n{prev_error}"
        deliver([html.escape(notice[:3000])])
        save_daily_file()
        return 1
    in_out = format_in_out_blocks(full, prev_full, date, prev_date)
    if in_out:
        deliver(in_out)
        print(f"{date}: 신규 진입·이탈({prev_date} 대비) 전송 완료")
    else:
        print(f"{date}: 신규 진입·이탈 종목 없음")
    save_daily_file()
    return 0


if __name__ == "__main__":
    sys.exit(main())
