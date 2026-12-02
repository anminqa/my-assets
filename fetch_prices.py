"""종목 시세를 받아 prices.json 으로 저장한다.

1) 네이버 증권 순위 목록 (자동으로 종목이 늘어남)
   - 국내주식 거래대금 상위 (코스피·코스닥)   m.stock.naver.com/api/stocks/priceTop/{KOSPI|KOSDAQ}
   - 국내 ETF 순자산 상위                    stock.naver.com/api/stockSecurity/etfs/v3/domestic
   - 미국주식 거래대금 상위 (나스닥·뉴욕)     api.stock.naver.com/stock/exchange/{NASDAQ|NYSE}/priceTop
   - 미국 ETF 거래대금 상위                  api.stock.naver.com/etf/priceTop
   - 코인 (업비트 원화 마켓)                 stock.naver.com/api/coin/rank/UPBIT
2) tickers.json 에 따로 적은 종목 (순위 밖 종목 보충)
   - 국내: 네이버 / 해외: 야후 파이낸스 / 코인: 업비트
3) 환율: 야후 파이낸스 KRW=X

사용법: python fetch_prices.py [저장할 경로]
"""
import json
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
# 목록별로 가져올 종목 수
LIMITS = {"kospi": 300, "kosdaq": 200, "kr_etf": 300, "nasdaq": 300, "nyse": 300, "us_etf": 300, "coin": 300}


def get_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


def to_num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def entry(name, price, change, cur):
    return {"name": name, "price": to_num(price), "change": to_num(change), "cur": cur}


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
            out[r["itemCode"]] = entry(r.get("itemName"), krx.get("currentPrice"), krx.get("changeRate"), "KRW")
    return out


def nv_us(kind, limit):
    if kind == "etf":
        url, key = "https://api.stock.naver.com/etf/priceTop?page={p}&pageSize={s}", "etfs"
    else:
        url, key = "https://api.stock.naver.com/stock/exchange/" + kind + "/priceTop?page={p}&pageSize={s}", "stocks"
    rows = paged(lambda p, s: get_json(url.format(p=p, s=s)).get(key, []), limit, size=50)
    out = {}
    for r in rows:
        sym = (r.get("symbolCode") or "").upper()
        if sym:
            name = r.get("stockName") or r.get("stockNameEng") or sym
            out[sym] = entry(name.strip(), r.get("closePrice"), r.get("fluctuationsRatio"), "USD")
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

    run("국내주식 코스피", lambda: nv_kr_stocks("KOSPI", LIMITS["kospi"]), "kr")
    run("국내주식 코스닥", lambda: nv_kr_stocks("KOSDAQ", LIMITS["kosdaq"]), "kr")
    run("국내 ETF", lambda: nv_kr_etfs(LIMITS["kr_etf"]), "kr")
    run("미국주식 나스닥", lambda: nv_us("NASDAQ", LIMITS["nasdaq"]), "us")
    run("미국주식 뉴욕", lambda: nv_us("NYSE", LIMITS["nyse"]), "us")
    run("미국 ETF", lambda: nv_us("etf", LIMITS["us_etf"]), "us")
    run("코인 업비트", lambda: nv_coins(LIMITS["coin"]), "coin")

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
