"""종목 시세를 받아 prices.json 으로 저장한다.

1) 네이버 증권 전체 목록 (상장 종목 전부, 새로 상장되면 자동으로 들어옴)
   - 국내 ETF 전체 (채권형·혼합형 구분 포함)   stock.naver.com/api/stockSecurity/etfs/v3/domestic
   - 국내 상장 전체 (코스피·코스닥, ETN·리츠 포함) m.stock.naver.com/api/stocks/priceTop/{KOSPI|KOSDAQ}
   - 미국 ETF 전체                             api.stock.naver.com/etf/priceTop
   - 미국주식 전체 (나스닥·뉴욕·아멕스)        api.stock.naver.com/stock/exchange/{NASDAQ|NYSE|AMEX}/priceTop
   - 코인 (업비트 원화 마켓)                   stock.naver.com/api/coin/rank/UPBIT
   ETF 에는 k 표시를 붙인다: "b" 채권형·머니마켓, "m" 혼합형 (IRP·DC 안전자산 계산용)
2) tickers.json 에 따로 적은 종목 (순위 밖 종목 보충)
   - 국내: 네이버 / 해외: 야후 파이낸스 / 코인: 업비트
3) 환율: 야후 파이낸스 KRW=X

사용법: python fetch_prices.py [저장할 경로]
"""
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
    "Referer": "https://stock.naver.com/",
}
ALL = 100000  # 목록 끝까지
# 미국 ETF 는 유형 정보가 없어 영문 이름으로 채권형을 추정한다
US_BOND = re.compile(r"\b(bond|bd|treasury|treas|t-bill|bills?|municipal|muni|aggregate|fixed income|tips|money market|ultra.?short|floating rate|mortgage|mbs|high yield)\b", re.I)
# 레버리지·인버스 상품은 채권이 기초자산이어도 안전자산이 아니다
LEVERED = re.compile(r"(\b[1-9](?:\.\d)?x\b|\bbull\b|\bbear\b|leveraged|inverse|ultrashort|ultrapro|proshares short|\bdaily\b|레버리지|인버스|선물\s*2X|2X|3X)", re.I)


def get_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


def to_num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def entry(name, price, change, cur, kind=None):
    e = {"name": name, "price": to_num(price), "change": to_num(change), "cur": cur}
    if kind:
        e["k"] = kind
    return e


def kr_etf_kind(t, name=""):
    t = t or ""
    if LEVERED.search(name or ""):
        return None
    if "채권형" in t or "머니마켓" in t:
        return "b"
    if "혼합형" in t:
        return "m"
    return None


def paged(fetch_page, limit, size=100):
    """fetch_page(page_no_from_1, size) -> list. limit 개가 찰 때까지 모은다."""
    out, page = [], 1
    while len(out) < limit:
        rows = fetch_page(page, size)
        if not rows:
            break
        out.extend(rows)
        if len(rows) < size:
            break
        page += 1
        time.sleep(0.15)
    return out[:limit]


# ---------- 네이버 순위 목록 ----------
def nv_kr_stocks(market, limit):
    rows = paged(lambda p, s: get_json(f"https://m.stock.naver.com/api/stocks/priceTop/{market}?page={p}&pageSize={s}").get("stocks", []), limit)
    return {r["itemCode"]: entry(r.get("stockName"), r.get("closePrice"), r.get("fluctuationsRatio"), "KRW") for r in rows if r.get("itemCode")}


def nv_kr_etfs(limit):
    def page(p, s):
        return get_json(f"https://stock.naver.com/api/stockSecurity/etfs/v3/domestic?listingType=aumDesc&size={s}&index={p - 1}").get("items", [])
    rows = paged(page, limit)
    out = {}
    for r in rows:
        krx = r.get("krx") or {}
        if r.get("itemCode") and krx.get("currentPrice") is not None:
            out[r["itemCode"]] = entry(r.get("itemName"), krx.get("currentPrice"), krx.get("changeRate"), "KRW", kr_etf_kind(r.get("etfType"), r.get("itemName")))
    return out


def nv_us(kind, limit):
    if kind == "etf":
        url, key = "https://api.stock.naver.com/etf/priceTop?page={p}&pageSize={s}", "etfs"
    else:
        url, key = "https://api.stock.naver.com/stock/exchange/" + kind + "/priceTop?page={p}&pageSize={s}", "stocks"
    kind_etf = kind == "etf"
    rows = paged(lambda p, s: get_json(url.format(p=p, s=s)).get(key, []), limit, size=50)
    out = {}
    for r in rows:
        sym = (r.get("symbolCode") or "").upper()
        if sym:
            name = r.get("stockName") or r.get("stockNameEng") or sym
            full = " ".join(filter(None, [r.get("stockNameEng"), r.get("stockName")]))
            k = "b" if kind_etf and US_BOND.search(full) and not LEVERED.search(full) else None
            out[sym] = entry(" ".join(name.split()), r.get("closePrice"), r.get("fluctuationsRatio"), "USD", k)
    return out


def nv_coins(limit):
    rows = paged(lambda p, s: get_json(f"https://stock.naver.com/api/coin/rank/UPBIT?sortType=marketValue&page={p}&pageSize={s}").get("contents", []), limit)
    return {r["nfTicker"].upper(): entry(r.get("krName") or r["nfTicker"], r.get("tradePrice"), r.get("changeRate"), "KRW") for r in rows if r.get("nfTicker") and r.get("tradePrice") is not None}


# ---------- 개별 종목 보충 ----------
def kr_stock(code):
    d = get_json(f"https://m.stock.naver.com/api/stock/{code}/basic")
    return entry(d.get("stockName") or code, d.get("closePrice"), d.get("fluctuationsRatio"), "KRW")


def yahoo(sym):
    d = get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=5d&interval=1d")
    m = d["chart"]["result"][0]["meta"]
    price = m.get("regularMarketPrice")
    prev = m.get("chartPreviousClose") or m.get("previousClose")
    change = round((price - prev) / prev * 100, 2) if price and prev else None
    return {"name": m.get("shortName") or m.get("longName") or sym, "price": price, "change": change, "cur": m.get("currency", "USD")}


def upbit(symbols):
    if not symbols:
        return {}
    names = {m["market"]: m["korean_name"] for m in get_json("https://api.upbit.com/v1/market/all")}
    out = {}
    for t in get_json("https://api.upbit.com/v1/ticker?markets=" + ",".join(f"KRW-{s}" for s in symbols)):
        sym = t["market"].split("-", 1)[1]
        out[sym] = {"name": names.get(t["market"], sym), "price": t.get("trade_price"), "change": round(t.get("signed_change_rate", 0) * 100, 2), "cur": "KRW"}
    return out


def main():
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "prices.json"
    extra = json.loads((HERE / "tickers.json").read_text(encoding="utf-8"))
    res = {"updated": datetime.now(timezone.utc).isoformat(), "usdkrw": None, "kr": {}, "us": {}, "coin": {}, "errors": []}

    def run(label, fn, target):
        try:
            got = fn()
            for k, v in got.items():
                res[target].setdefault(k, v)
            print(f"  {label}: {len(got)}")
        except Exception as e:  # noqa: BLE001
            res["errors"].append(f"{label}: {e}")

    try:
        res["usdkrw"] = yahoo("KRW=X")["price"]
    except Exception as e:  # noqa: BLE001
        res["errors"].append(f"환율: {e}")

    # ETF 목록을 먼저 받아 채권형 표시(k)가 남도록 한다
    run("국내 ETF", lambda: nv_kr_etfs(ALL), "kr")
    run("국내 코스피", lambda: nv_kr_stocks("KOSPI", ALL), "kr")
    run("국내 코스닥", lambda: nv_kr_stocks("KOSDAQ", ALL), "kr")
    run("미국 ETF", lambda: nv_us("etf", ALL), "us")
    run("미국 나스닥", lambda: nv_us("NASDAQ", ALL), "us")
    run("미국 뉴욕", lambda: nv_us("NYSE", ALL), "us")
    run("미국 아멕스", lambda: nv_us("AMEX", ALL), "us")
    run("코인 업비트", lambda: nv_coins(ALL), "coin")

    # tickers.json 보충 (순위 목록에 없는 종목만)
    for code in extra.get("kr", []):
        if code not in res["kr"]:
            try:
                res["kr"][code] = kr_stock(code)
            except Exception as e:  # noqa: BLE001
                res["errors"].append(f"국내 {code}: {e}")
            time.sleep(0.15)
    for sym in extra.get("us", []):
        if sym.upper() not in res["us"]:
            try:
                res["us"][sym.upper()] = yahoo(sym)
            except Exception as e:  # noqa: BLE001
                res["errors"].append(f"해외 {sym}: {e}")
            time.sleep(0.15)
    missing_coins = [s for s in extra.get("coin", []) if s.upper() not in res["coin"]]
    if missing_coins:
        try:
            res["coin"].update(upbit(missing_coins))
        except Exception as e:  # noqa: BLE001
            res["errors"].append(f"코인 보충: {e}")

    got = len(res["kr"]) + len(res["us"]) + len(res["coin"])
    if got == 0:
        sys.exit("시세를 하나도 받지 못했습니다: " + "; ".join(res["errors"]))

    # 이번에 못 받은 종목은 직전 값으로 유지 (순위 밖으로 밀려난 보유 종목이 사라지지 않게, 최대 7일)
    if out_path.exists():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))
            now = datetime.now(timezone.utc)
            for k in ("kr", "us", "coin"):
                for sym, v in old.get(k, {}).items():
                    if sym in res[k]:
                        continue
                    seen = v.get("seen") or old.get("updated")
                    try:
                        age = (now - datetime.fromisoformat(seen)).days
                    except (TypeError, ValueError):
                        age = 0
                    if age <= 7:
                        res[k][sym] = {**v, "stale": True, "seen": seen}
            res["usdkrw"] = res["usdkrw"] or old.get("usdkrw")
        except (ValueError, OSError):
            pass

    out_path.write_text(json.dumps(res, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"OK: kr {len(res['kr'])}, us {len(res['us'])}, coin {len(res['coin'])}, usdkrw={res['usdkrw']}, errors={len(res['errors'])}")
    for e in res["errors"]:
        print("  !", e)


if __name__ == "__main__":
    main()
