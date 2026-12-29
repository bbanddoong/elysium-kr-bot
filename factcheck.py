"""초안을 쓰기 전에 출처를 거슬러 올라가고 수치를 확인한다 (운영 가이드의 팩트체크 순서).

소싱 → 원출처 추적 → 데이터 검증 → 초안 → 관리자 승인

- 원출처 추적: 인용 글을 원본까지(최대 MAX_DEPTH단계) 따라가고, 글마다 계정 생성일과
  티어 1·공식 계정 여부를 본다 (project.json의 tier1_accounts, official_accounts).
- 데이터 검증: 글 속 수치를 Claude로 뽑아 아래 규칙으로 남길지 정한다.
  · $KNTQ 공급량·투자자·바이백 수치는 공식 계정 글에 있을 때만 남긴다
  · 공식 계정이나 티어 1 계정이 쓴 수치는 그대로 남긴다
  · 그 밖의 수치는 DefiLlama 값과 FACT_TOLERANCE(기본 10%) 안이면 남기고,
    기간이 없거나, DefiLlama에서 못 찾거나, 맞지 않으면 뺀다
  · DefiLlama에 접속하지 못하면 확인할 수 없으니 그 수치는 뺀다 (메모에 따로 적는다)
- DefiLlama로 확인한 수치가 초안에 남으면 링크 아래에 "*Data source: DefiLlama"를 붙인다.
- 확인 결과는 초안과 따로 "검증 메모"로 DM에 보낸다. 게시 버튼은 초안만 공지방에 복사한다.
상호 팔로워와 유저네임 변경 이력은 X API로 볼 수 없어 메모에 직접 확인하라고 적는다.
"""

import re
from datetime import datetime, timezone

import project
import trends

MAX_DEPTH = 3  # 인용을 따라가는 최대 단계 (단계마다 X 읽기 요금이 든다)
LLAMA = "https://api.llama.fi"
SOURCE_LINE = "*Data source: DefiLlama"
SOURCE_LINE_RE = re.compile(r"^\*?\s*data\s*source\s*:", re.I)

KNTQ_METRICS = {"token_supply", "investors", "buyback"}
LLAMA_METRICS = {"tvl", "app_fees", "app_revenue", "chain_fees", "dex_volume", "perp_volume"}
METRIC_KO = {"tvl": "TVL", "app_fees": "앱 수수료", "app_revenue": "앱 수익", "chain_fees": "체인(가스) 수수료",
             "dex_volume": "DEX 거래량", "perp_volume": "무기한 거래량", "token_supply": "공급량",
             "investors": "투자", "buyback": "바이백", "other": "수치"}
PERIOD_FIELD = {"24h": "total24h", "7d": "total7d", "30d": "total30d", "all": "totalAllTime"}
# DefiLlama 표기와 글에서 흔히 쓰는 이름이 다른 체인
CHAIN_ALIASES = {"optimism": "optimism", "op mainnet": "optimism", "op": "optimism", "avalanche": "avalanche",
                 "avax": "avalanche", "bnb chain": "bsc", "bnb": "bsc", "bsc": "bsc", "hyperliquid": "hyperliquid",
                 "hyperliquid l1": "hyperliquid", "hyperevm": "hyperliquid", "ethereum": "ethereum",
                 "solana": "solana", "base": "base", "arbitrum": "arbitrum", "monad": "monad", "sui": "sui",
                 "polygon": "polygon", "tron": "tron", "sonic": "sonic", "berachain": "berachain"}


class LlamaDown(Exception):
    """DefiLlama에 접속하지 못함 (네트워크·서버 오류)."""


def _lower_set(names):
    return {n.strip().lstrip("@").lower() for n in names if n and n.strip()}


TIER1 = _lower_set(project.TIER1_ACCOUNTS)
OFFICIAL = _lower_set(project.OFFICIAL_ACCOUNTS)
# 관리자가 골라 추적하는 계정 (공식·티어 1이 아니면 수치는 일반 계정처럼 확인하되, 계정 검증은 묻지 않는다)
TRACKED = _lower_set(a.split(":")[0] for a in project.WATCH_ACCOUNTS)


def account_kind(handle):
    h = (handle or "").lstrip("@").lower()
    if h in OFFICIAL:
        return "official"
    if h in TIER1:
        return "tier1"
    return "tracked" if h in TRACKED else "general"


def account_age_days(p):
    created = p.get("author_created")
    if not created:
        return None
    try:
        t = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - t).days


# ---------------------------------------------------------------- 원출처 추적

def trace(posts):
    """{글 번호: [글, 인용 원문, 그 원문이 인용한 글, ...]}. 원문을 못 가져오면 거기서 멈춘다."""
    chains = {p["id"]: [p] for p in posts}
    known = {p["id"]: p for p in posts}
    for _ in range(MAX_DEPTH):
        need = {q for c in chains.values() if (q := c[-1].get("quoted_id")) and len(c) <= MAX_DEPTH}
        missing = sorted(need - set(known))
        if missing:
            try:
                for q in trends.parse_tweets(trends.x_get("tweets", {"ids": ",".join(missing), **trends.TWEET_PARAMS})):
                    known[q["id"]] = q
            except Exception as e:
                print(f"  인용 원문 가져오기 실패 (거기까지만 추적): {e}")
        grew = False
        for c in chains.values():
            q = c[-1].get("quoted_id")
            if q and len(c) <= MAX_DEPTH and q in known and all(x["id"] != q for x in c):
                c.append(known[q])
                grew = True
        if not grew:
            break
    return chains


def describe_account(p):
    kind = {"official": "공식", "tier1": "티어 1", "tracked": "추적 계정", "general": "일반"}[account_kind(p["author"])]
    age = account_age_days(p)
    if age is None:
        return f"@{p['author']} ({kind})"
    span = f"{age}일" if age < 60 else f"{age // 30}개월" if age < 730 else f"{age // 365}년"
    new = ", 새 계정" if kind == "일반" and age < project.NEW_ACCOUNT_DAYS else ""
    return f"@{p['author']} ({kind}, 계정 {span}{new})"


def chain_text(chain):
    """Claude에게 보여 줄 글 묶음. 글마다 쓴 계정을 머리에 적는다."""
    parts = []
    for depth, p in enumerate(chain):
        head = "글" if depth == 0 else f"이 글이 인용한 원문 ({depth}단계)"
        parts.append(f"({head} — {describe_account(p)} {p['url']})\n{p['text']}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- DefiLlama

_cache = {}


def llama_get(path, params=None):
    """DefiLlama 공개 API. 404·400은 None(없음), 접속 실패·5xx는 LlamaDown."""
    key = (path, tuple(sorted((params or {}).items())))
    if key in _cache:
        return _cache[key]
    try:
        r = trends.http("GET", LLAMA + path, params=params, timeout=20)
    except Exception as e:
        raise LlamaDown(str(e)) from e
    if r.status_code in (400, 404):
        _cache[key] = None
        return None
    if r.status_code >= 300:
        raise LlamaDown(f"DefiLlama {path} {r.status_code}")
    try:
        data = r.json()
    except ValueError as e:
        raise LlamaDown(f"DefiLlama {path} 응답을 읽지 못함") from e
    _cache[key] = data
    return data


def chain_keys(name):
    """DefiLlama 경로에 넣을 체인 이름 후보."""
    n = (name or "").strip()
    if n.lower() == project.NAME.lower() or n.lower() in _lower_set(project.LLAMA_CHAIN_KEYS):
        return list(project.LLAMA_CHAIN_KEYS)
    alias = CHAIN_ALIASES.get(n.lower())
    return [alias] if alias else [n, n.lower()] if n else []


def chain_tvl(name):
    chains = llama_get("/v2/chains") or []
    wanted = _lower_set(chain_keys(name)) | {name.lower()}
    for c in chains:
        if str(c.get("name", "")).lower() in wanted:
            return c.get("tvl")
    return None


def _overview_total(kind, name, field, data_type=None):
    for key in chain_keys(name):
        params = {"excludeTotalDataChart": "true", "excludeTotalDataChartBreakdown": "true"}
        if data_type:
            params["dataType"] = data_type
        data = llama_get(f"/overview/{kind}/{key}", params)
        if data and data.get(field) is not None:
            return data[field]
    return None


def _protocol_slug(name):
    want = (name or "").strip().lower()
    for p in llama_get("/protocols") or []:
        if want and want in (str(p.get("name", "")).lower(), str(p.get("slug", "")).lower()):
            return p.get("slug"), p
    return None, None


def _summary_total(kind, slug, field, data_type=None):
    data = llama_get(f"/summary/{kind}/{slug}", {"dataType": data_type} if data_type else None)
    return data.get(field) if data else None


def llama_value(c):
    """주장 하나의 DefiLlama 값 (USD). 못 찾으면 None. 접속 실패면 LlamaDown."""
    metric, period, subject = c["metric"], c["period"], c["subject"] or project.NAME
    field = PERIOD_FIELD.get(period)
    is_chain = c["subject_type"] == "chain" or subject.lower() == project.NAME.lower()
    if metric == "tvl":
        if is_chain:
            return chain_tvl(subject)
        _, p = _protocol_slug(subject)
        return p.get("tvl") if p else None
    if not field:
        return None
    if is_chain:
        if metric == "app_fees":
            return _overview_total("fees", subject, field)
        if metric == "app_revenue":
            return _overview_total("fees", subject, field, "dailyRevenue")
        if metric == "dex_volume":
            return _overview_total("dexs", subject, field)
        if metric == "perp_volume":
            return _overview_total("derivatives", subject, field)
        if metric == "chain_fees":
            slug = project.LLAMA_CHAIN_FEES_PROTOCOL if subject.lower() == project.NAME.lower() else subject.lower()
            return _summary_total("fees", slug, field) if slug else None
        return None
    slug, _ = _protocol_slug(subject)
    if not slug:
        return None
    if metric in ("app_fees", "chain_fees"):
        return _summary_total("fees", slug, field)
    if metric == "app_revenue":
        return _summary_total("fees", slug, field, "dailyRevenue")
    if metric == "dex_volume":
        return _summary_total("dexs", slug, field)
    if metric == "perp_volume":
        return _summary_total("derivatives", slug, field)
    return None


def llama_page(c):
    subject = c.get("subject") or project.NAME
    if c.get("subject_type") == "chain" or subject.lower() == project.NAME.lower():
        return f"https://defillama.com/chain/{project.LLAMA_CHAIN_KEYS[0] if subject.lower() == project.NAME.lower() else subject}"
    try:
        slug, _ = _protocol_slug(subject)  # 이미 읽은 목록이라 다시 묻지 않는다
    except LlamaDown:
        slug = None
    return f"https://defillama.com/protocol/{slug}" if slug else "https://defillama.com"


def llama_probe():
    """/status용: DefiLlama에서 메인 체인 30일 앱 수수료를 읽어 본다. (값 또는 None, 오류 문구)"""
    try:
        return _overview_total("fees", project.NAME, "total30d"), ""
    except LlamaDown as e:
        return None, str(e)


# ---------------------------------------------------------------- 수치 뽑기·판정

EXTRACT_SYSTEM = f"""당신은 {project.COMMUNITY} 공지 채널의 팩트체커입니다.
각 [번호] 묶음의 글(인용한 원문 포함)에서 공지에 들어갈 수 있는 수치 주장을 모두 뽑습니다.
금액, 거래량, TVL, 수수료, 수익, 공급량, 투자 규모, 바이백, 사용자 수, 비율, 다른 체인·프로젝트와 비교한 수치를 포함합니다.
날짜, 시각, 기간의 길이, 버전·블록 번호, 순위 숫자 자체는 뽑지 않습니다. 수치가 없으면 items를 비웁니다.
항목마다:
- index: 묶음 번호
- claim: 글에 쓰인 표현 그대로 (예: "30-day app fees $9.6M")
- said_by: 그 수치를 쓴 계정 (@ 없이, 묶음 머리에 적힌 계정 중 하나. 여럿이면 가장 원본에 가까운 계정)
- subject: 수치의 주인 (체인·프로젝트·토큰 이름, 예: Elysium, Avalanche, Kinetiq)
- subject_type: chain, protocol, token, other 중 하나
- metric: tvl, app_fees(체인 위 앱들이 낸 수수료), app_revenue, chain_fees(가스비·네트워크 수수료),
  dex_volume, perp_volume, token_supply, investors(투자·라운드), buyback, other 중 하나
- period: 24h, 7d, 30d, all(누적), current(TVL·공급량처럼 지금 값), none(기간이 글에 없음) 중 하나
- value: 숫자만, 단위를 풀어서 (예: $9.6M → 9600000, 46.4만 달러 → 464000)
- unit: USD, percent, count, 또는 토큰 심볼 (예: HYPE)
이미지(차트·표·캡처) 속 수치도 뽑습니다. 이미지 앞에 적힌 계정이 그 이미지를 올린 계정입니다 (said_by)."""

CLAIM_FIELDS = ["claim", "said_by", "subject", "subject_type", "metric", "period", "value", "unit"]


MAX_IMAGES = 3  # 묶음마다 Claude에게 보여 줄 이미지 수 (초안 쓸 때와 같게)


def chain_images(chain):
    """[(올린 계정, 이미지 주소)] — 글과 인용 원문의 이미지 (초안을 쓸 때 보여 주는 것과 같은 범위)."""
    return [(x["author"], u) for x in chain[:2] for u in x.get("images", [])][:MAX_IMAGES]


def extract_claims(texts, images=None):
    """texts: [묶음 글], images: [[(계정, 이미지 주소)]] (묶음마다). {묶음 번호: [주장]}"""
    if not texts:
        return {}
    images = images or [[] for _ in texts]
    content = []
    for i, t in enumerate(texts):
        content.append({"type": "text", "text": f"[{i}]\n{t}"})
        for author, url in images[i] if i < len(images) else []:
            content.append({"type": "text", "text": f"([{i}] @{author} 글의 이미지)"})
            content.append({"type": "image", "source": {"type": "url", "url": url}})
    items = trends.ask_claude(EXTRACT_SYSTEM, content, CLAIM_FIELDS)
    out = {}
    for it in items:
        if 0 <= it.get("index", -1) < len(texts):
            out.setdefault(it["index"], []).append(normalize_claim(it))
    return out


def normalize_claim(it):
    c = {f: (it.get(f) or "").strip() for f in CLAIM_FIELDS}
    c["said_by"] = c["said_by"].lstrip("@")
    try:
        c["value"] = float(re.sub(r"[^0-9.eE+-]", "", c["value"]))
    except ValueError:
        c["value"] = None
    if c["metric"] not in METRIC_KO:
        c["metric"] = "other"
    return c


def fmt_usd(v):
    if v is None:
        return "?"
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            n = v / div
            return (f"${n:,.2f}" if n < 100 else f"${n:,.0f}").rstrip("0").rstrip(".") + suf
    return f"${v:,.0f}"


def judge(c, llama_state):
    """주장 하나를 판정한다. llama_state: {"down": 오류 문구 또는 ""} (한 번 실패하면 더 묻지 않는다)."""
    kind = account_kind(c["said_by"])
    r = dict(c, keep=False, via=None, llama=None, why="")
    if c["metric"] in KNTQ_METRICS:
        if kind == "official":
            r.update(keep=True, via="official", why=f"공식 계정 @{c['said_by']} 글")
        else:
            r["why"] = "공식 글에서 확인하지 못해 뺐습니다"
        return r
    if kind in ("official", "tier1"):
        r.update(keep=True, via=kind, why=f"{'공식' if kind == 'official' else '티어 1'} 계정 @{c['said_by']} 글")
        return r
    if c["metric"] not in LLAMA_METRICS or c["unit"].upper() != "USD" or c["value"] is None:
        r["why"] = "DefiLlama로 확인할 수 없는 수치라 뺐습니다"
        return r
    if c["metric"] != "tvl" and c["period"] not in PERIOD_FIELD:
        r["why"] = "기간이 없어 뺐습니다"
        if not llama_state.get("down"):  # 참고로 30일 값을 보여 준다 (가이드 예시처럼)
            try:
                ref = llama_value(dict(c, period="30d"))
            except LlamaDown as e:
                llama_state["down"] = str(e) or "접속 실패"
                ref = None
            if ref:
                r["why"] += f" (DefiLlama 30일 {fmt_usd(ref)})"
        return r
    if llama_state.get("down"):
        r["why"] = "DefiLlama에 접속하지 못해 확인하지 못하고 뺐습니다"
        return r
    try:
        v = llama_value(c)
    except LlamaDown as e:
        llama_state["down"] = str(e) or "접속 실패"
        r["why"] = "DefiLlama에 접속하지 못해 확인하지 못하고 뺐습니다"
        return r
    r["llama"] = v
    if not v:
        r["why"] = "DefiLlama에서 찾지 못해 뺐습니다"
    elif abs(c["value"] - v) / abs(v) <= project.FACT_TOLERANCE:
        r.update(keep=True, via="defillama", why=f"DefiLlama {fmt_usd(v)}")
    else:
        r["why"] = f"맞지 않아 뺐습니다 (DefiLlama {fmt_usd(v)})"
    return r


def check(texts, images=None):
    """[묶음 글] → ([[판정]] 묶음 순서대로, DefiLlama 접속 실패 문구). images: 묶음마다 [(계정, 주소)].
    수치 뽑기가 실패하면 그 묶음은 [{"error": ...}] 하나로 돌려준다 (초안은 검증 없이 쓰고 메모에 적는다)."""
    try:
        claims = extract_claims(texts, images)
    except Exception as e:
        print(f"  ! 수치 뽑기 실패 (검증 없이 진행): {e}")
        return [[{"error": str(e)[:200]}] for _ in texts], ""
    state = {"down": ""}
    return [[judge(c, state) for c in claims.get(i, [])] for i in range(len(texts))], state["down"]


def verdict_block(results):
    """초안을 쓰는 Claude에게 줄 검증 결과."""
    if not results:
        return "검증 결과: 이 글에는 확인할 수치가 없습니다. 원문에 수치가 있어도 쓰지 않습니다."
    if any("error" in r for r in results):
        return ""
    keep = [f"- {r['claim']}" for r in results if r["keep"]]
    drop = [f"- {r['claim']} ({r['why']})" for r in results if not r["keep"]]
    lines = ["검증 결과 (초안의 수치는 이 결과를 따릅니다)"]
    lines += ["사용할 수 있는 수치:"] + (keep or ["- 없음"])
    lines += ["쓰면 안 되는 수치 (이 수치와 이 수치에 기댄 비교·순위 문장은 쓰지 않습니다):"] + (drop or ["- 없음"])
    lines.append("검증 결과에 없는 수치는 원문에 있어도 쓰지 않습니다 (날짜·시각·기간은 제외).")
    return "\n".join(lines)


# ---------------------------------------------------------------- 초안 마무리

NUM_RE = re.compile(r"\$?\s?(\d[\d,]*(?:\.\d+)?)\s*(K|M|B|k|m|b|천|만|억|조)?\b")
_MULT = {"k": 1e3, "m": 1e6, "b": 1e9, "천": 1e3, "만": 1e4, "억": 1e8, "조": 1e12}


def numbers_in(text):
    out = []
    for m in NUM_RE.finditer(text):
        try:
            n = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        out.append(n * _MULT.get((m.group(2) or "").lower(), 1))
    return out


def leaked(draft, results):
    """초안에 남아 있는 '뺀 수치' 주장 목록 (값이 1% 안으로 같은 숫자가 있으면 남은 것으로 본다)."""
    nums = numbers_in(strip_source_line(draft))
    out = []
    for r in results:
        if r.get("keep", True) or not r.get("value"):
            continue
        kept_same = any(k.get("keep") and k.get("value") and abs(k["value"] - r["value"]) <= abs(r["value"]) * 0.01
                        for k in results)
        if not kept_same and any(abs(n - r["value"]) <= abs(r["value"]) * 0.01 for n in nums):
            out.append(r)
    return out


REMOVE_SYSTEM = """당신은 공지 초안 편집자입니다. 초안에서 주어진 수치와, 그 수치에 기댄 비교·순위 문장을 뺍니다.
다른 문장과 형식(제목, + 목록, 빈 줄, 맨 아래 링크)은 그대로 둡니다. 제목에 뺄 수치가 있으면 남은 내용으로 제목을 고칩니다.
items에 index 0 하나를 넣고 draft에 고친 초안 전체를 씁니다."""


def remove_figures(draft, items):
    """뺀 수치가 초안에 남으면 Claude로 한 번 지운다. 실패하면 원래 초안을 돌려준다."""
    listing = "\n".join(f"- {r['claim']}" for r in items)
    try:
        out = trends.ask_claude(REMOVE_SYSTEM, f"초안:\n{draft}\n\n뺄 수치:\n{listing}", ["draft"])
        return (out[0].get("draft") or draft).strip() if out else draft
    except Exception as e:
        print(f"  ! 수치 빼기 실패: {e}")
        return draft


def strip_source_line(draft):
    return "\n".join(l for l in draft.strip().split("\n") if not SOURCE_LINE_RE.match(l.strip())).strip()


def finish(draft, results, prev_draft=""):
    """뺀 수치가 남았으면 지우고, DefiLlama로 확인한 수치가 남아 있으면 맨 아래에 출처 줄을 붙인다.
    prev_draft: 답장으로 고치는 경우의 이전 초안. 이전 초안에 출처 줄이 있었으면, 이전 초안의 수치가
    고친 초안에 하나라도 남을 때만 출처 줄을 유지한다 (관리자가 새로 넣은 수치는 DefiLlama 확인이 아님).
    (초안, 경고 문구) 를 돌려준다. 경고는 메모에 쓴다."""
    warn = ""
    results = [r for r in results if "error" not in r]
    if leaked(draft, results):
        draft = remove_figures(draft, leaked(draft, results))
        rest = leaked(draft, results)
        if rest:
            warn = "⚠️ 뺀 수치가 초안에 남아 있을 수 있습니다: " + ", ".join(r["claim"] for r in rest)
    body = strip_source_line(draft)
    nums = numbers_in(body)
    verified = [r for r in results if r.get("via") == "defillama"
                and any(abs(n - r["value"]) <= abs(r["value"]) * 0.01 for n in nums)]
    carried = False
    if prev_draft and any(SOURCE_LINE_RE.match(l.strip()) for l in prev_draft.split("\n")):
        prev_nums = [n for n in numbers_in(strip_source_line(prev_draft)) if n >= 100]  # 날짜 같은 작은 수 제외
        carried = any(abs(n - pn) <= pn * 0.01 for n in nums for pn in prev_nums)
    if verified or carried:
        body += "\n\n" + SOURCE_LINE
    return body, warn


def memo(chains, results, warn="", llama_down="", unchecked_images=False):
    """초안과 따로 보내는 검증 메모 (게시되지 않음). 보낼 내용이 없으면 빈 문자열.
    unchecked_images: 봇이 볼 수 없었던 이미지가 있으면 True (그 속 수치는 확인하지 못했다고 적는다)."""
    failed = next((r["error"] for r in results if "error" in r), "")
    results = [r for r in results if "error" not in r]
    general = [p for c in chains for p in c if account_kind(p["author"]) == "general"]
    if not (results or general or warn or failed or unchecked_images):
        return ""
    lines = ["🔎 검증 메모 (공지방에 올라가지 않습니다)"]
    if failed:
        lines.append(f"⚠️ 수치 검증이 실패해 확인 없이 쓴 초안입니다. 수치를 직접 확인해 주세요 ({failed[:100]})")
    for c in chains:
        if len(c) > 1 or general:
            lines.append("출처 추적: " + " → ".join(describe_account(p) for p in c))
    for r in results:
        mark = "✅" if r["keep"] else "❌"
        period = {"24h": "24시간", "7d": "7일", "30d": "30일", "all": "누적"}.get(r["period"], "")
        label = f"{r['subject'] or project.NAME} {period} {METRIC_KO[r['metric']]}".replace("  ", " ")
        lines.append(f"{mark} {label}: {r['claim']} — {r['why']}")
    if llama_down:
        lines.append(f"⚠️ DefiLlama 접속 실패: {llama_down[:120]}. 확인할 수치를 뺐으니 필요하면 직접 확인해 넣어 주세요.")
    if warn:
        lines.append(warn)
    if unchecked_images:
        lines.append("⚠️ 첨부 이미지 속 수치는 확인하지 못했습니다. 초안에 이미지 수치가 있으면 직접 확인해 주세요.")
    if general:
        lines.append("직접 확인할 것: 일반 계정의 상호 팔로워, 유저네임 변경 이력 (프로필의 가입일을 누르면 보입니다)")
    pages = sorted({llama_page(r) for r in results if r.get("via") == "defillama"})
    if pages:
        lines.append("DefiLlama 값은 바뀌니 게시 전에 캡처해 두세요: " + " ".join(pages))
    return "\n".join(lines)


def send_memo(text, reply_to=None):
    if not text:
        return
    params = {"chat_id": trends.TG_ADMIN_ID, "text": text, "link_preview_options": {"is_disabled": True}}
    if reply_to:
        params["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    try:
        trends.tg("sendMessage", **params)
    except Exception as e:
        print(f"  ! 검증 메모 전송 실패: {e}")
