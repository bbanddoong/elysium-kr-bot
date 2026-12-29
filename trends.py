"""X에서 프로젝트(project.json) 화제글을 모아 관리자 텔레그램 DM으로 트렌드 리포트를 보낸다.

GitHub Actions에서 6시간마다 실행된다.
1. X 최근 검색으로 지난 6시간의 프로젝트 관련 글을 가져온다 (가져온 글 수만큼 X 요금 발생).
2. 반응(좋아요·리포스트·조회수)으로 순위를 매겨 상위 후보를 고른다.
3. Claude가 그중 Top 5를 골라 한국어로 요약하고, 소식마다 공지방 스타일(STYLE.md)의 초안을 쓴다.
4. 관리자 DM으로 보낸다: 요약 목록 1개 + 소식마다 원문 사진·영상을 붙인 초안 미리보기.
   미리보기의 [공지방에 게시]를 누르면 bot.py가 그 미리보기를 그대로 공지방에 복사한다.
"""

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import anthropic
import requests
from requests_oauthlib import OAuth1

import project

TG_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TG_ADMIN_ID = os.environ["TELEGRAM_ADMIN_ID"].strip()
DRY_RUN = os.environ.get("DRY_RUN", "").strip().lower() in ("1", "true", "yes")
# 한 번에 가져올 글 수 (10~100). 글 1개마다 X 읽기 요금이 붙는다.
FETCH_COUNT = int(os.environ.get("TRENDS_FETCH_COUNT") or 50)
WINDOW_HOURS = int(os.environ.get("TRENDS_WINDOW_HOURS") or 6)
QUERY = project.TRENDS_QUERY  # project.json의 trend_keywords (TRENDS_QUERY 환경변수가 있으면 그 값)
# 관리자가 "지금 제일 나은 것 하나"를 요청할 때: 엄격한 기준 대신 후보 중 최선 1개를 반드시 고른다
BEST_ONE = os.environ.get("TRENDS_BEST_ONE", "").strip().lower() in ("1", "true", "yes")
TOP_N = 1 if BEST_ONE else 5
CANDIDATES = 15  # Claude에게 넘길 후보 수 (스팸 걸러내고 Top 5 고르기용)
# 이전에 제안한 소식 기록. 같은 소식이 다음 리포트에 또 나오지 않게 한다 (워크플로가 trends-state 브랜치에 보관).
HISTORY_FILE = Path(os.environ.get("TRENDS_HISTORY") or "history.json")
HISTORY_HOURS = 72
# 계정 추적·DM 링크로 보낸 초안 기록 (봇이 watch-state 브랜치의 watch.json "sent"에 남긴다).
# 트렌드 리포트가 같은 글·같은 소식을 다시 고르지 않게 함께 본다.
SENT_FILE = Path(os.environ.get("WATCH_STATE") or "watch.json")

STYLE = (Path(__file__).parent / "STYLE.md").read_text(encoding="utf-8")
# 푸터는 관리자 DM에 고정된 메시지를 그대로 쓴다. 공지방 푸터의 로고는 커스텀 이모지라
# 글자로는 재현이 안 되고, 고정 메시지의 서식 정보(entities)를 복사해야 그대로 나온다.
# 고정 메시지가 없을 때만 아래 기본 푸터를 쓴다.
# 기본 푸터와 링크는 project.json의 footer_name, footer_links로 만든다.
DEFAULT_FOOTER = project.DEFAULT_FOOTER
DEFAULT_FOOTER_LINKS = project.FOOTER_LINKS

KST = timezone(timedelta(hours=9))


def http(method, url, **kw):
    """일시적인 네트워크 끊김(Connection reset 등)은 잠시 뒤 두 번까지 다시 시도한다."""
    for attempt in range(3):
        try:
            return requests.request(method, url, **kw)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def tg(method, **params):
    if DRY_RUN:
        print(f"[DRY_RUN] {method} {list(params)}")
        return {"message_id": 0} if method != "sendMediaGroup" else [{"message_id": 0}]
    r = http("POST", f"https://api.telegram.org/bot{TG_TOKEN}/{method}", json=params, timeout=120)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method} 실패: {data.get('description')}")
    return data["result"]


def tg_send(text, html_mode=False):
    # 텔레그램 메시지는 4096자 제한이 있어 나눠 보낸다
    chunks, cur = [], ""
    for para in text.split("\n\n"):
        if cur and len(cur) + len(para) + 2 > 4000:
            chunks.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    chunks.append(cur)
    for c in chunks:
        if DRY_RUN:
            print(c + "\n" + "-" * 40)
            continue
        body = {"chat_id": TG_ADMIN_ID, "text": c, "disable_web_page_preview": True}
        if html_mode:
            body["parse_mode"] = "HTML"
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", json=body, timeout=30)
        if not r.json().get("ok"):
            raise RuntimeError(f"Telegram 전송 실패: {r.text}")


# ---------------------------------------------------------------- X 검색

X_OAUTH1_KEYS = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")


class BearerAuth(requests.auth.AuthBase):
    """X 앱 전용 인증 (Bearer Token). 읽기(검색·타임라인·글 조회)만 하면 이것으로 충분하다."""

    def __init__(self, token):
        self.token = token

    def __call__(self, r):
        r.headers["Authorization"] = f"Bearer {self.token}"
        return r


def x_auth():
    """X 읽기용 인증. X_BEARER_TOKEN이 있으면 그것을 쓰고,
    없으면 예전처럼 OAuth 1.0a 키 4개(X_API_KEY 등)로 읽는다."""
    token = os.environ.get("X_BEARER_TOKEN", "").strip()
    if token:
        return BearerAuth(token)
    if all(os.environ.get(k) for k in X_OAUTH1_KEYS):
        return OAuth1(*(os.environ[k] for k in X_OAUTH1_KEYS))
    raise RuntimeError("X 읽기 키가 없습니다. Secrets에 X_BEARER_TOKEN을 넣어 주세요.")


def x_get(path, params):
    r = http("GET", f"https://api.x.com/2/{path}", auth=x_auth(), params=params, timeout=30)
    if r.status_code >= 300:
        raise RuntimeError(f"X 조회 실패 ({r.status_code}): {r.text[:500]}")
    return r.json()


TWEET_PARAMS = {
    # note_tweet: Premium 계정의 긴 글 전문 (없으면 text는 앞부분만 잘려 옴)
    "tweet.fields": "public_metrics,created_at,lang,author_id,attachments,note_tweet,referenced_tweets",
    "expansions": "author_id,attachments.media_keys",
    "user.fields": "username,name,verified,public_metrics,created_at",  # created_at: 계정 생성일 (팩트체크)
    "media.fields": "type,url,variants,preview_image_url",
}


def parse_tweets(data):
    users = {u["id"]: u for u in data.get("includes", {}).get("users", [])}
    media = {m["media_key"]: m for m in data.get("includes", {}).get("media", [])}
    posts = []
    for t in data.get("data", []):
        u = users.get(t["author_id"], {})
        m = t.get("public_metrics", {})
        items = [media[k] for k in t.get("attachments", {}).get("media_keys", []) if k in media]
        photos = [m["url"] for m in items if m.get("type") == "photo" and m.get("url")]
        videos = [m for m in items if m.get("type") in ("video", "animated_gif")]
        # 영상은 화질별 mp4 주소 중 높은 화질부터 시도한다 (텔레그램은 20MB 넘는 주소는 못 받음)
        video_urls = sorted((v for m in videos[:1] for v in m.get("variants", [])
                             if v.get("content_type") == "video/mp4"),
                            key=lambda v: v.get("bit_rate", 0), reverse=True)
        quoted = [r["id"] for r in t.get("referenced_tweets", []) if r["type"] == "quoted"]
        posts.append({
            "id": t["id"],
            "text": (t.get("note_tweet") or {}).get("text") or t["text"],
            "author": u.get("username", "?"),
            "author_created": u.get("created_at"),
            "followers": u.get("public_metrics", {}).get("followers_count", 0),
            "likes": m.get("like_count", 0),
            "reposts": m.get("retweet_count", 0) + m.get("quote_count", 0),
            "replies": m.get("reply_count", 0),
            "views": m.get("impression_count", 0),
            "media": "동영상" if videos else "사진" if photos else "",
            "photos": photos[:4],
            # Claude가 읽을 이미지: 사진, 없으면 영상 썸네일
            "images": photos[:4] or [m["preview_image_url"] for m in videos if m.get("preview_image_url")][:1],
            "video_urls": [v["url"] for v in video_urls],
            "quoted_id": quoted[0] if quoted else None,
            "url": f"https://x.com/{u.get('username', 'i')}/status/{t['id']}",
        })
    return posts


def fetch_posts():
    start = datetime.now(timezone.utc) - timedelta(hours=WINDOW_HOURS)
    return parse_tweets(x_get("tweets/search/recent", {
        "query": QUERY,
        "max_results": max(10, min(100, FETCH_COUNT)),
        "sort_order": "relevancy",
        "start_time": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        **TWEET_PARAMS,
    }))


def fetch_quoted(posts):
    """고른 글이 인용한 원문을 가져온다 (최대 TOP_N개라 읽기 요금도 그만큼만)."""
    ids = [p["quoted_id"] for p in posts if p["quoted_id"]]
    if not ids:
        return {}
    try:
        return {q["id"]: q for q in parse_tweets(x_get("tweets", {"ids": ",".join(ids), **TWEET_PARAMS}))}
    except RuntimeError as e:
        print(f"  인용 원문 가져오기 실패 (원문 없이 진행): {e}")
        return {}


def score(p):
    return p["likes"] + 3 * p["reposts"] + p["replies"] + p["views"] / 1000


# ---------------------------------------------------------------- Claude: 고르기 → 초안 쓰기

SELECT_SYSTEM = f"""당신은 {project.COMMUNITY} 텔레그램 공지 채널 '{project.CHANNEL}'의 에디터를 돕습니다.
X에서 모은 {project.NAME} 관련 글 후보 중 공지방에 올릴 만한 소식을 최대 {TOP_N}개 고릅니다. 기준은 엄격하게 적용합니다.

우선 고를 것 (1차 소식)
- {project.NAME}·생태계 팀의 공식 발표: 업데이트, 출시, 상장, 파트너십, 연동
- 새로 확인된 사실이나 기록: 지표 신기록, 주요 기관·기업의 참여, 규제 관련 진전

고르지 말 것
- 다른 사람이 정리한 분석·리서치 스레드, 해설, 전망, 의견
- 이미 알려진 소식을 다시 모은 요약·주간 정리·뉴스 모음 (다른 언어 정리글 포함)
- 가격 이야기, 트레이딩 포지션 자랑, 홍보성 글, 스팸, 에어드랍 사기
- 하루치 수익·거래량 같은 일상적인 수치 업데이트 (신기록이 아니면)
- 사칭·스캠 주의 같은 일반 보안 안내 (예: 스레드 아래 답글에 공식 계정처럼 보이는 글은 스캠, DM·가짜 링크 주의).
  단, 실제로 해킹·익스플로잇·자금 손실이 일어났다는 사고 소식은 고를 수 있습니다

같은 소식을 다룬 글이 여러 개면 가장 원본(발표 당사자)에 가까운 글 하나만 고릅니다.
만든 지 얼마 안 된 일반 계정(새 계정)의 수치 글은 더 엄격하게 봅니다. 공식·티어 1 계정 글을 먼저 고릅니다.
기준에 맞는 글이 적으면 적게, 없으면 items를 비웁니다. 억지로 채우지 않습니다.
각 글을 한국어 1~2문장으로 요약합니다 (summary_ko, 에디터가 훑어보기용)."""

DRAFT_SYSTEM = f"""당신은 {project.COMMUNITY} 텔레그램 공지 채널 '{project.CHANNEL}'의 에디터입니다.
각 X 글(본문, 첨부 이미지, 인용한 원문 포함)을 읽고 아래 스타일 가이드를 그대로 따른 공지 초안을 씁니다.
- 제목 → 본문 → 레퍼런스 링크(해당 글의 URL) 순서이며, 푸터는 쓰지 않습니다 (자동으로 붙음).
- 이미지 속 글자·표·차트 내용과 인용 원문까지 읽고, 스타일 가이드의 분량대로 간결하게 핵심만 담습니다.
- 원문에 없는 사실은 추가하지 말고, 확인되지 않은 주장은 그렇다고 밝힙니다.
- 글마다 주어진 '검증 결과'를 따릅니다. 쓰면 안 되는 수치와 그 수치에 기댄 비교·순위 문장은 쓰지 않습니다.
- 데이터 출처 줄(*Data source: ...)과 검증 이야기는 쓰지 않습니다 (봇이 따로 붙이고 따로 알림).
- 쓸 수 있는 수치를 빼고 나면 전할 소식이 남지 않으면 draft는 비우고 skip에 이유를 한 줄로 씁니다.
  그렇지 않으면 skip은 빈 문자열입니다.

<style_guide>
{STYLE}
</style_guide>"""


def schema(fields):
    return {
        "type": "object",
        "properties": {"items": {"type": "array", "items": {
            "type": "object",
            "properties": {"index": {"type": "integer", "description": "글 번호"},
                           **{f: {"type": "string"} for f in fields}},
            "required": ["index", *fields],
            "additionalProperties": False,
        }}},
        "required": ["items"],
        "additionalProperties": False,
    }


def ask_claude(system, content, fields):
    response = anthropic.Anthropic().beta.messages.create(
        model="claude-opus-5-5",
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # 안전 필터로 거절되면 다른 모델로 자동 재시도
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema(fields)}},
        system=system,
        messages=[{"role": "user", "content": content}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude가 요청을 거절했습니다")
    return json.loads(next(b.text for b in response.content if b.type == "text"))["items"]


def load_history():
    try:
        items = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cutoff = datetime.now(timezone.utc).timestamp() - HISTORY_HOURS * 3600
    return [h for h in items if h.get("ts", 0) >= cutoff]


def save_history(history, selected, results=None):
    now = datetime.now(timezone.utc).timestamp()
    results = results or {}
    history = history + [{"id": p["id"], "quoted_id": p["quoted_id"], "url": p["url"],
                           "summary": summary, "ts": now, "result": results.get(p["id"], "no draft")}
                          for summary, p in selected]
    HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=False, indent=1), encoding="utf-8")


def load_sent():
    """계정 추적·DM 링크로 보낸 초안 기록 중 최근 HISTORY_HOURS시간 것."""
    try:
        items = json.loads(SENT_FILE.read_text(encoding="utf-8")).get("sent", [])
    except (OSError, ValueError, AttributeError):
        return []
    cutoff = datetime.now(timezone.utc).timestamp() - HISTORY_HOURS * 3600
    return [h for h in items if isinstance(h, dict) and h.get("ts", 0) >= cutoff]


def seen_ids(log):
    """기록에 있는 글 번호와 그 글들이 인용한 원문 번호."""
    return {i for h in log for i in (h.get("id"), h.get("quoted_id")) if i}


def drop_seen(posts, history):
    """이미 보낸 글, 그 글을 인용한 글, 같은 원문을 인용한 글은 뺀다."""
    seen = seen_ids(history)
    return [p for p in posts if p["id"] not in seen and p["quoted_id"] not in seen]


KIND_RULE = f"""kind: 글이 주로 다루는 소식의 주인
- core: {project.NAME} 자체({", ".join(project.TREND_KEYWORDS)})와 그 팀의 소식. 공식 계정이 직접 발표한 연동·파트너십도 core.
- ecosystem: {project.NAME} 위에서 만들거나 연동하는 다른 프로젝트(디앱, DEX, 런치패드, 지갑, 브리지, 해커톤 팀 등)의 소식.
- warning: 누가 올렸든 사칭·스캠 주의 같은 일반 보안 안내 (예: 스레드 아래 답글에 공식 계정처럼 보이는 글은 스캠, DM·가짜 링크 주의).
  실제로 해킹·익스플로잇·자금 손실이 일어났다는 사고 소식은 warning이 아니라 core 또는 ecosystem.
project_handle: ecosystem이면 그 프로젝트의 X 계정 이름(@ 없이, 글에서 확인될 때만), 아니면 빈 문자열."""

CHECK_SYSTEM = f"""당신은 {project.COMMUNITY} 텔레그램 공지 채널 '{project.CHANNEL}'의 에디터를 돕습니다.
새 X 글 [0] 하나를 보고 items에 index 0 항목 하나를 넣어 답합니다.

duplicate_of: 최근 3일 동안 이미 보낸 소식과 같은 발표·사건이면 겹치는 이전 소식을 그대로 적고, 아니면 빈 문자열.
- 같은 발표를 다시 알리는 글은 중복입니다: 리마인더, 카운트다운, 재공유, 번역, 요약, 같은 내용의 다른 계정 글.
- 출시일 확정, 실제 출시, 새 수치처럼 눈에 띄는 새 진전이 있으면 중복이 아닙니다.
- 애매하면 중복이 아닌 쪽으로 판단합니다 (소식을 놓치는 것보다 한 번 더 보내는 편이 낫습니다).

{KIND_RULE}"""


def check_post(text, author, log):
    """계정 추적 글 하나를 본다. (겹치는 이전 소식 또는 "", kind, project_handle)"""
    summaries = list(dict.fromkeys(h["summary"] for h in log if h.get("summary")))
    content = f"[0] @{author} 새 글:\n{text}\n\n최근 3일 동안 이미 보낸 소식:\n" + (
        "\n".join(f"- {s}" for s in summaries) or "(없음)")
    items = ask_claude(CHECK_SYSTEM, content, ["duplicate_of", "kind", "project_handle"])
    it = items[0] if items else {}
    return (it.get("duplicate_of") or "").strip(), it.get("kind", "core"), \
        (it.get("project_handle") or "").strip().lstrip("@")


# 생태계 프로젝트 소식은 이 계정(project.json의 ecosystem_shoutout_account)이 최근에
# 그 프로젝트를 언급·리포스트·인용했을 때만 보낸다. 비우면 이 조건을 쓰지 않는다.
SHOUTOUT_ACCOUNT = project.SHOUTOUT_ACCOUNT
SHOUTOUT_DAYS = project.SHOUTOUT_DAYS
_shout_cache = {}


def shoutouts():
    """(언급된 계정 이름들(소문자), 리포스트·인용·답글한 글 번호들). 15분 동안 다시 쓴다."""
    if _shout_cache.get("at", 0) > time.time() - 900:
        return _shout_cache["value"]
    uid = x_get(f"users/by/username/{SHOUTOUT_ACCOUNT}", {})["data"]["id"]
    start = (datetime.now(timezone.utc) - timedelta(days=SHOUTOUT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = x_get(f"users/{uid}/tweets", {
        "max_results": 100, "start_time": start, "tweet.fields": "entities,referenced_tweets",
        "expansions": "referenced_tweets.id.author_id,entities.mentions.username", "user.fields": "username"})
    users = {u["username"].lower() for u in data.get("includes", {}).get("users", []) if u.get("username")}
    ids = set()
    for t in data.get("data", []):
        users |= {m["username"].lower() for m in t.get("entities", {}).get("mentions", []) if m.get("username")}
        ids |= {r["id"] for r in t.get("referenced_tweets", [])}
    _shout_cache.update(at=time.time(), value=(users, ids))
    return users, ids


def is_shouted(author, handle, post_id, quoted_id):
    """생태계 프로젝트 글이 SHOUTOUT_ACCOUNT의 언급을 받았는지. 확인이 안 되면 False."""
    if not SHOUTOUT_ACCOUNT or author.lower() == SHOUTOUT_ACCOUNT.lower():
        return True
    try:
        users, ids = shoutouts()
    except Exception as e:
        print(f"  ! @{SHOUTOUT_ACCOUNT} 글 확인 실패: {e}")
        return False
    return (post_id in ids or (quoted_id and quoted_id in ids)
            or author.lower() in users or bool(handle and handle.lower() in users))


def gate_ecosystem(selected):
    """사칭·스캠 주의 같은 일반 보안 안내와, 언급을 못 받은 생태계 프로젝트 소식을 뺀다.
    (남은 것, 뺀 글 번호들)"""
    keep, blocked = [], set()
    for summary, p in selected:
        if p.get("kind") == "warning":
            print(f"  - 사칭·스캠 주의 안내라 뺌: {summary} ({p['url']})")
            blocked.add(p["id"])
        elif p.get("kind") == "ecosystem" and not is_shouted(
                p["author"], p.get("project_handle"), p["id"], p["quoted_id"]):
            print(f"  - @{SHOUTOUT_ACCOUNT} 언급 없는 생태계 소식이라 뺌: {summary} ({p['url']})")
            blocked.add(p["id"])
        else:
            keep.append((summary, p))
    return keep, blocked


def draft_title(draft):
    """초안의 첫 줄(제목)을 기록용 요약으로 쓴다."""
    line = next((l.strip() for l in (draft or "").splitlines() if l.strip()), "")
    return re.sub(r"[*_`<>]", "", line)[:120]


def select(candidates, history=(), best_one=BEST_ONE):
    """1단계: 글 텍스트만 보고 Top N을 고른다 (이미지를 안 넣어 저렴)."""
    import factcheck

    listing = "\n\n".join(
        f"[{i}] {factcheck.describe_account(p)} (팔로워 {p['followers']:,}) "
        f"❤️{p['likes']} 🔁{p['reposts']} 💬{p['replies']} 👁{p['views']}"
        f"{' [' + p['media'] + ' 첨부]' if p['media'] else ''}\n{p['url']}\n{p['text']}"
        for i, p in enumerate(candidates)
    )
    content = f"지난 {WINDOW_HOURS}시간 X 후보 글:\n\n{listing}"
    if history:
        recent = "\n".join(dict.fromkeys(f"- {h['summary']}" for h in history
                                          if h.get("summary") and h.get("result", "sent") == "sent"))
        content += ("\n\n최근 3일 동안 이미 보낸 소식 (같은 발표·사건·수치를 다룬 글은 "
                    "눈에 띄는 새 진전이 없으면 고르지 마세요. 같은 소식의 리마인더·카운트다운·"
                    f"재공유·번역도 고르지 않습니다):\n{recent}")
    system = SELECT_SYSTEM
    if best_one:
        system += ("\n\n이번에는 관리자가 '지금 그나마 제일 볼만한 글 하나'를 요청했습니다. "
                   "위 기준에 딱 맞지 않더라도 후보 중 가장 가치 있는 글 1개를 반드시 고르세요 "
                   "(스팸·사기·가격 자랑만은 제외). 단, 이미 보낸 소식과 같은 이야기는 고르지 않고, "
                   "그런 글뿐이면 items를 비웁니다.")
    system += "\n\n고른 글마다 아래 두 값도 적습니다.\n" + KIND_RULE
    items = ask_claude(system, content, ["summary_ko", "kind", "project_handle"])
    picked = []
    for it in items[:1 if best_one else TOP_N]:
        if 0 <= it["index"] < len(candidates):
            p = candidates[it["index"]]
            p["kind"] = it.get("kind") or "core"
            p["project_handle"] = (it.get("project_handle") or "").strip().lstrip("@")
            picked.append((it["summary_ko"], p))
    return picked


def write_drafts(posts):
    """2단계: 고른 글의 원출처를 추적하고 수치를 확인한 뒤, 이미지·인용 원문까지 보여주고 초안을 쓴다.
    {번호: (초안, 검증 메모)}와 {번호: 건너뛴 이유}를 돌려준다."""
    import factcheck

    chains = factcheck.trace(posts)
    chain_list = [chains[p["id"]] for p in posts]
    checks, down = factcheck.check([factcheck.chain_text(c) for c in chain_list],
                                   [factcheck.chain_images(c) for c in chain_list])
    content = []
    for i, (p, c) in enumerate(zip(posts, chain_list)):
        content.append({"type": "text", "text": f"[{i}] " + factcheck.chain_text(c)
                        + "\n\n" + factcheck.verdict_block(checks[i])})
        for _, url in factcheck.chain_images(c):  # 수치를 뽑을 때 본 이미지와 같은 범위
            content.append({"type": "image", "source": {"type": "url", "url": url}})
    content.append({"type": "text", "text": "위 글마다 공지 초안을 써 주세요. 레퍼런스 링크는 [번호] 글의 URL입니다."})
    items = ask_claude(DRAFT_SYSTEM, content, ["draft", "skip"])
    drafts, skipped = {}, {}
    for it in items:
        i = it["index"]
        if not 0 <= i < len(posts):
            continue
        if (it.get("skip") or "").strip() and not (it.get("draft") or "").strip():
            skipped[i] = it["skip"].strip()
            continue
        if not (it.get("draft") or "").strip():
            continue
        draft, warn = factcheck.finish(it["draft"], checks[i])
        drafts[i] = (draft, factcheck.memo([chain_list[i]], checks[i], warn, down))
    return drafts, skipped


# ---------------------------------------------------------------- 초안 미리보기

def publish_buttons(ids):
    data = ",".join(map(str, ids))
    return {"inline_keyboard": [[
        {"text": "📤 공지방에 게시", "callback_data": f"pub:{data}"},
        {"text": "❌ 건너뛰기", "callback_data": f"skip:{data}"},
    ]]}


def u16(text):
    """텔레그램 서식 위치는 UTF-16 단위로 센다."""
    return len(text.encode("utf-16-le")) // 2


def load_footer():
    """관리자 DM에 고정된 푸터 메시지의 (글자, 서식)을 가져온다."""
    try:
        pinned = tg("getChat", chat_id=TG_ADMIN_ID).get("pinned_message") or {}
    except RuntimeError as e:
        print(f"  고정 메시지 읽기 실패: {e}")
        pinned = {}
    text = pinned.get("text") or pinned.get("caption") or ""
    if project.FOOTER_NAME in text:
        return text.strip(), pinned.get("entities") or pinned.get("caption_entities") or []
    print("  ! DM에 고정된 푸터가 없어 기본 푸터를 씁니다")
    ents = []
    for word, url in DEFAULT_FOOTER_LINKS:
        pos = DEFAULT_FOOTER.rindex(word.strip())
        ents.append({"type": "text_link", "offset": u16(DEFAULT_FOOTER[:pos]),
                     "length": u16(word.strip()), "url": url})
    return DEFAULT_FOOTER, ents


TITLE_MAX = 60  # 이보다 긴 첫 줄은 제목이 아니라 본문으로 본다 (제목 없이 시작하는 1인칭 번역 등)


def title_entity(draft):
    """첫 줄이 제목(짧은 한 줄 + 빈 줄)이면 굵게 표시할 서식을 돌려준다."""
    first, sep, rest = draft.partition("\n\n")
    if sep and rest.strip() and "\n" not in first and 0 < len(first) <= TITLE_MAX:
        return [{"type": "bold", "offset": 0, "length": u16(first)}]
    return []


URL_ONLY_RE = re.compile(r"(?:https?://\S+\s*)+")
SOURCE_LINE_RE = re.compile(r"\*?\s*data\s*source\s*:", re.I)  # 맨 아래 "*Data source: DefiLlama"


def section_heading_entities(draft):
    """주간 업데이트처럼 소제목이 있는 글은 소제목만 굵게 + 인용으로 표시한다.
    소제목: 짧은 한 줄(+로 시작하지 않음)이고 바로 다음 줄이 '+ '로 시작하는 줄."""
    lines = draft.split("\n")
    ents, pos = [], 0
    for i, line in enumerate(lines):
        t = line.strip()
        nxt = lines[i + 1].lstrip() if i + 1 < len(lines) else ""
        if (t and len(t) <= 30 and not t.startswith(("+", "http")) and nxt.startswith("+ ")
                and i > 0):  # 첫 줄은 글 제목
            start = pos + u16(line[:len(line) - len(line.lstrip())])
            ents += [{"type": "blockquote", "offset": start, "length": u16(t)},
                     {"type": "bold", "offset": start, "length": u16(t)}]
        pos += u16(line) + 1
    return ents


def body_quote_entity(draft):
    """제목과 맨 아래 링크 사이의 본문을 텔레그램 인용(blockquote)으로 감싼다.
    소제목이 있는 글은 본문 전체 대신 소제목만 인용한다."""
    headings = section_heading_entities(draft)
    if headings:
        return headings
    paras = draft.split("\n\n")
    start = 1 if title_entity(draft) else 0
    end = len(paras)
    while end > start and (URL_ONLY_RE.fullmatch(paras[end - 1].strip())
                           or SOURCE_LINE_RE.match(paras[end - 1].strip())):
        end -= 1  # 맨 아래 레퍼런스 링크와 데이터 출처 줄은 인용 밖에 둔다
    if end <= start:
        return []
    before = "\n\n".join(paras[:start]) + ("\n\n" if start else "")
    body = "\n\n".join(paras[start:end])
    return [{"type": "blockquote", "offset": u16(before), "length": u16(body)}]


def compose(draft, footer, quote=True):
    """초안 + 푸터를 하나의 (글자, 서식)으로 합친다.
    제목은 굵게, 본문은 인용 블록으로 감싸고(quote), 푸터 서식은 위치만 뒤로 민다."""
    draft = draft.strip()
    head = draft + "\n\n"
    ftext, fents = footer
    shift = u16(head)
    ents = title_entity(draft) + (body_quote_entity(draft) if quote else [])
    return head + ftext, ents + [dict(e, offset=e["offset"] + shift) for e in fents]


def send_media(p, caption=None):
    """원문 사진·영상을 보낸다. 보낸 메시지 번호 목록을 돌려주고, 못 보내면 빈 목록."""
    cap = {"caption": caption[0], "caption_entities": caption[1]} if caption else {}
    base = {"chat_id": TG_ADMIN_ID}
    if p["video_urls"]:
        for url in p["video_urls"]:
            try:
                return [tg("sendVideo", **base, video=url, **cap)["message_id"]]
            except RuntimeError as e:
                print(f"  영상 전송 실패, 다음 화질 시도: {e}")
        return []
    try:
        if len(p["photos"]) == 1:
            return [tg("sendPhoto", **base, photo=p["photos"][0], **cap)["message_id"]]
        if p["photos"]:
            group = [{"type": "photo", "media": u} for u in p["photos"]]
            group[0].update(cap)
            return [m["message_id"] for m in tg("sendMediaGroup", **base, media=group)]
    except RuntimeError as e:
        print(f"  사진 전송 실패: {e}")
    return []


def send_draft(draft, p, footer):
    """초안 미리보기를 보낸다. 공지방에 올라갈 모습 그대로이고, 끝에 게시 버튼이 붙는다.
    버튼이 달린 메시지 번호를 돌려준다."""
    body = compose(draft, footer)
    has_media = bool(p["photos"] or p["video_urls"])
    # 텔레그램 사진·영상 설명은 1024자까지라, 짧으면 미디어+설명 한 개로 보낸다
    if has_media and u16(body[0]) <= 1024:
        if len(p["photos"]) > 1 and not p["video_urls"]:  # 앨범에는 버튼을 못 붙여 따로 보낸다
            ids = send_media(p, caption=body)
            if ids:
                return tg("sendMessage", chat_id=TG_ADMIN_ID, text="⬆️ 위 초안을 공지방에 올릴까요?",
                          reply_markup=publish_buttons(ids))["message_id"]
        else:
            sent = send_media(p, caption=body)
            if sent:
                tg("editMessageReplyMarkup", chat_id=TG_ADMIN_ID, message_id=sent[0],
                   reply_markup=publish_buttons(sent))
                return sent[0]
    # 설명이 길거나 미디어가 없으면: 미디어(있으면) → 본문 순서로 보낸다
    ids = send_media(p) if has_media else []
    if has_media and not ids:
        tg_send("⚠️ 원문 사진·영상을 가져오지 못했습니다. 아래 초안을 게시한 뒤 직접 첨부해 주세요.")
    msg = tg("sendMessage", chat_id=TG_ADMIN_ID, text=body[0], entities=body[1],
             link_preview_options={"is_disabled": True})
    ids.append(msg["message_id"])
    tg("editMessageReplyMarkup", chat_id=TG_ADMIN_ID, message_id=msg["message_id"],
       reply_markup=publish_buttons(ids))
    return msg["message_id"]  # 검증 메모를 이 메시지에 답장으로 붙인다


# ---------------------------------------------------------------- 메인

def main():
    now = datetime.now(KST).strftime("%m/%d %H시")
    try:
        posts = fetch_posts()
        print(f"X에서 {len(posts)}개 가져옴")
        if not posts:
            tg_send(f"📭 {project.NAME} 트렌드 ({now}): 새 소식 없음")
            return
        history = load_history()
        # 트렌드 리포트가 보낸 것 + 계정 추적·DM 링크로 보낸 것을 함께 보고 중복을 거른다
        log = history + load_sent()
        fresh = drop_seen(posts, log)
        print(f"이미 보낸 글 {len(posts) - len(fresh)}개 제외 (계정 추적·DM 기록 {len(log) - len(history)}건 포함)")
        candidates = sorted(fresh, key=score, reverse=True)[:CANDIDATES]
        # 기준에 맞는 소식이 없으면 억지로 1건을 고르지 않는다 ("새 소식 없음").
        # 관리자가 직접 돌리는 "제일 볼만한 1건"(best_one) 실행은 그대로 있다.
        selected, _ = gate_ecosystem(select(candidates, log)) if candidates else ([], set())
        drafts, skipped = write_drafts([p for _, p in selected]) if selected else ({}, {})
    except Exception as e:
        tg_send(f"⚠️ {project.NAME} 트렌드 리포트 실패 ({now})\n\n{str(e)[:800]}")
        raise

    # 요약 목록 없이 소식별 초안 미리보기만 보낸다
    picked = [(drafts[i], p) for i, (summary, p) in enumerate(selected) if drafts.get(i)]
    for i, (summary, p) in enumerate(selected):
        print(f"  - {summary} ({p['url']})" + (f" → 건너뜀: {skipped[i]}" if i in skipped else ""))
    if not picked:  # 리포트가 돌았다는 것만 짧게 알린다
        extra = f"\n(고른 글 {len(skipped)}개는 출처·수치 확인을 통과한 내용이 없어 건너뜀)" if skipped else ""
        tg_send(f"📭 {project.NAME} 트렌드 ({now}): 새 소식 없음{extra}")
    footer = load_footer() if picked else None
    # 초안별 전송 결과 (history.json에 남겨 로그 없이도 확인할 수 있게)
    results = {p["id"]: f"skipped: {skipped[i][:150]}" for i, (_, p) in enumerate(selected) if i in skipped}
    for (draft, note), p in picked:
        try:
            msg_id = send_draft(draft, p, footer)
            results[p["id"]] = "sent"
            import factcheck
            factcheck.send_memo(note, reply_to=msg_id)
        except Exception as e:
            print(f"  ✗ 초안 전송 실패: {e}")
            results[p["id"]] = f"error: {str(e)[:200]}"
            try:
                tg_send(f"⚠️ 초안 전송 실패: {str(e)[:300]}\n\n{draft}")
            except Exception as e2:
                results[p["id"]] += f" / 알림도 실패: {str(e2)[:100]}"
    if not DRY_RUN:
        save_history(history, selected, results)


if __name__ == "__main__":
    # factcheck.py가 "trends"로 불러 쓰므로, 같은 모듈 하나로 돌게 이름으로 다시 불러 실행한다
    import trends as _trends
    _trends.main()
