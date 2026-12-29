"""프로젝트별 설정 (project.json). 다른 프로젝트에 쓸 때는 project.json과 STYLE.md만 고친다.

project.json 항목
- project_name      : 프로젝트 이름. 알림 문구·AI 프롬프트에 쓰인다 (예: "Elysium")
- community_name    : 커뮤니티 이름 (예: "Elysium 한국 커뮤니티")
- channel_name      : 공지방 이름 (예: "Elysium_KR 공지방")
- trend_keywords    : 트렌드 리포트 X 검색 키워드. OR로 묶어 검색한다
- trends_query      : X 검색어를 직접 쓰고 싶을 때만 (비우면 trend_keywords로 만든다)
- related_keywords  : 계정 추적에서 "계정:kw"로 지정한 계정은 이 키워드가 들어간 글만 가져온다
- watch_accounts    : 새 글을 추적할 X 계정. "계정:kw"는 관련 글만 (예전 표기 ":hype"도 같은 뜻)
- watch_tg_channels : 새 글을 추적할 텔레그램 공개 채널 아이디
- footer_name       : 공지 푸터 첫 줄의 이름. DM 고정 푸터를 알아보는 표시이기도 하다
- x_posting         : true면 공지방 글을 X에도 올릴지 관리자에게 묻는다. false면 텔레그램에만 게시
                      (X 키는 트렌드 검색·계정 추적·X 링크 읽기에 계속 쓰인다)
- footer_links      : [글자, 링크] 목록. 푸터 둘째 줄 "공지방 | 채팅방 | X"가 된다.
                      앞의 두 글자(예: 공지방, 채팅방)가 들어간 줄을 푸터로 보고 X에는 빼고 올린다

- fact_check        : 팩트체크 설정. tier1_accounts(수치를 그대로 써도 되는 계정), official_accounts(공식 계정),
                      new_account_days, tolerance(DefiLlama와 차이 허용 비율), defillama_chain_keys,
                      defillama_chain_fees_protocol

워크플로 환경변수가 있으면 그 값이 우선한다: TRENDS_QUERY, WATCH_ACCOUNTS, WATCH_TG_CHANNELS
"""

import json
import os
import re
from pathlib import Path

CONFIG = json.loads((Path(__file__).parent / "project.json").read_text(encoding="utf-8"))

NAME = CONFIG["project_name"]
COMMUNITY = CONFIG.get("community_name") or f"{NAME} 커뮤니티"
CHANNEL = CONFIG.get("channel_name") or f"{NAME} 공지방"
FOOTER_NAME = CONFIG["footer_name"]
FOOTER_LINKS = [(label, url) for label, url in CONFIG.get("footer_links", [])]
# 예전 저장소처럼 항목이 없으면 X 게시를 켠 것으로 본다
X_POSTING = bool(CONFIG.get("x_posting", True))
# 생태계 프로젝트 소식은 이 X 계정이 최근 N일 안에 언급·리포스트·인용했을 때만 초안을 쓴다 (비우면 끔)
SHOUTOUT_ACCOUNT = (CONFIG.get("ecosystem_shoutout_account") or "").strip().lstrip("@")
SHOUTOUT_DAYS = int(CONFIG.get("ecosystem_shoutout_days") or 7)

# 팩트체크 (factcheck.py). 운영 가이드: 소싱 → 원출처 추적 → 데이터 검증 → 초안 → 관리자 승인
_fc = CONFIG.get("fact_check") or {}
# 수치를 그대로 가져와도 되는 X 계정 (리서치사·크립토 미디어). @ 없이
TIER1_ACCOUNTS = [a.lstrip("@") for a in _fc.get("tier1_accounts", [])]
# 공식 계정. $KNTQ 공급량·투자자·바이백 수치는 이 계정들 글에 있을 때만 쓴다
OFFICIAL_ACCOUNTS = [a.lstrip("@") for a in _fc.get("official_accounts", [])]
NEW_ACCOUNT_DAYS = int(_fc.get("new_account_days") or 180)  # 이보다 새 일반 계정은 메모에 "새 계정" 표시
FACT_TOLERANCE = float(_fc.get("tolerance") or 0.10)  # DefiLlama 값과 이 비율 안이면 맞는 것으로 본다
# DefiLlama에서 이 프로젝트 체인을 찾을 이름 (앞에서부터 시도). 체인 페이지 링크에는 첫 번째를 쓴다
LLAMA_CHAIN_KEYS = _fc.get("defillama_chain_keys") or [NAME]
# 체인(가스) 수수료를 읽을 DefiLlama 프로토콜 이름 (/summary/fees/<이 값>)
LLAMA_CHAIN_FEES_PROTOCOL = _fc.get("defillama_chain_fees_protocol") or NAME.lower()


def _query_term(k):
    k = k.strip()
    return f'"{k}"' if " " in k or "-" in k else k


TREND_KEYWORDS = CONFIG.get("trend_keywords") or [NAME]
TRENDS_QUERY = (os.environ.get("TRENDS_QUERY") or CONFIG.get("trends_query")
                or "(" + " OR ".join(map(_query_term, TREND_KEYWORDS)) + ") -is:retweet -is:reply")

RELATED_KEYWORDS = CONFIG.get("related_keywords") or TREND_KEYWORDS


def _keyword_pattern(k):
    k = k.strip()
    if k.startswith("$"):  # 티커: $KNTQ (대소문자 그대로)
        return re.escape(k) + r"\b"
    return r"(?i:" + re.escape(k) + ")"


RELATED_RE = re.compile("|".join(map(_keyword_pattern, RELATED_KEYWORDS)))


def _list(env_name, key):
    raw = os.environ.get(env_name)
    items = raw.split(",") if raw and raw.strip() else CONFIG.get(key, [])
    return [s.strip() for s in items if s and s.strip()]


WATCH_ACCOUNTS = _list("WATCH_ACCOUNTS", "watch_accounts")
WATCH_TG_CHANNELS = _list("WATCH_TG_CHANNELS", "watch_tg_channels")

# 기본 푸터 (DM에 고정된 푸터가 없을 때만 쓴다)
DEFAULT_FOOTER = FOOTER_NAME + "\n" + " | ".join(label for label, _ in FOOTER_LINKS)

# 공지 끝의 푸터 줄. X에는 빼고 올린다.
#   Elysium_KR
#   공지방 | 채팅방        (숨은 링크가 펼쳐지면 '공지방 (https://t.me/...) | ...')
_labels = [re.escape(label.strip()) for label, _ in FOOTER_LINKS[:2]] or [re.escape(FOOTER_NAME)]
FOOTER_RE = re.compile(r"\s*(?:\n[^\n]*" + re.escape(FOOTER_NAME) + r"[^\n]*)?\n[^\n]*"
                       + r"[^\n]*".join(_labels) + r"[^\n]*\s*$")
