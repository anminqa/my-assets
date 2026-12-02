"""tickers.json 에 적힌 종목의 현재가를 받아 prices.json 으로 저장한다.

- 국내주식: 네이버 증권 (종목코드 6자리, 예: 005930)
- 해외주식: 야후 파이낸스 (티커, 예: VOO)  · 달러 가격
- 코인: 업비트 원화 마켓 (심볼, 예: BTC)
- 환율: 야후 파이낸스 KRW=X (1달러 = ?원)

사용법: python fetch_prices.py [저장할 경로]
"""
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"}


def get_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def to_num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def kr_stock(code):
    d = get_json(f"https://m.stock.naver.com/api/stock/{code}/basic")
    price = to_num(d.get("closePrice"))
    ratio = to_num(d.get("fluctuationsRatio"))
    return {"name": d.get("stockName") or code, "price": price, "change": ratio, "cur": "KRW"}


def yahoo(sym):
    d = get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=5d&interval=1d")
    m = d["chart"]["result"][0]["meta"]
    price = m.get("regularMarketPrice")
    prev = m.get("chartPreviousClose") or m.get("previousClose")
    change = round((price - prev) / prev * 100, 2) if price and prev else None
    return {"name": m.get("shortName") or m.get("longName") or sym, "price": price, "change": change, "cur": m.get("currency", "USD")}


def coins(symbols):
    if not symbols:
        return {}
    names = {m["market"]: m["korean_name"] for m in get_json("https://api.upbit.com/v1/market/all")}
    markets = ",".join(f"KRW-{s}" for s in symbols)
    out = {}
    for t in get_json(f"https://api.upbit.com/v1/ticker?markets={markets}"):
        sym = t["market"].split("-", 1)[1]
        out[sym] = {
            "name": names.get(t["market"], sym),
            "price": t.get("trade_price"),
            "change": round(t.get("signed_change_rate", 0) * 100, 2),
            "cur": "KRW",
        }
    return out


def main():
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "prices.json"
    tickers = json.loads((HERE / "tickers.json").read_text(encoding="utf-8"))
    result = {"updated": datetime.now(timezone.utc).isoformat(), "usdkrw": None, "kr": {}, "us": {}, "coin": {}, "errors": []}

    try:
        result["usdkrw"] = yahoo("KRW=X")["price"]
    except Exception as e:  # noqa: BLE001
        result["errors"].append(f"환율: {e}")

    for code in tickers.get("kr", []):
        try:
            result["kr"][code] = kr_stock(code)
        except Exception as e:  # noqa: BLE001
            result["errors"].append(f"국내 {code}: {e}")
        time.sleep(0.2)

    for sym in tickers.get("us", []):
        try:
            result["us"][sym] = yahoo(sym)
        except Exception as e:  # noqa: BLE001
            result["errors"].append(f"해외 {sym}: {e}")
        time.sleep(0.2)

    try:
        result["coin"] = coins(tickers.get("coin", []))
    except Exception as e:  # noqa: BLE001
        result["errors"].append(f"코인: {e}")

    got = len(result["kr"]) + len(result["us"]) + len(result["coin"])
    if got == 0:
        sys.exit("시세를 하나도 받지 못했습니다: " + "; ".join(result["errors"]))

    # 직전 파일의 값으로 빈 칸 메우기 (일시적 오류로 종목이 사라지지 않게)
    if out_path.exists():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))
            for k in ("kr", "us", "coin"):
                for sym, v in old.get(k, {}).items():
                    result[k].setdefault(sym, {**v, "stale": True})
            result["usdkrw"] = result["usdkrw"] or old.get("usdkrw")
        except (ValueError, OSError):
            pass

    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"OK: {got} prices, usdkrw={result['usdkrw']}, errors={len(result['errors'])}")
    for e in result["errors"]:
        print("  !", e)


if __name__ == "__main__":
    main()
