"""Fetch one US trading day of market data (Yahoo chart, Treasury CSV, RSS headlines) and
render the data tables as Markdown. Usage: python3 fetch_us.py 2026-12-15

Writes jobs/data/<day>/us.json (raw numbers) and us_tables.md (tables built by code, not by the LLM).
Only the stdlib is used. 403s are reported, never bypassed. No personal data in requests."""
import csv, datetime as dt, io, json, os, re, sys, urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from common import http_get

DAY = sys.argv[1] if len(sys.argv) > 1 else dt.date.today().isoformat()
OUT = os.path.join(os.path.dirname(__file__), "data", DAY)
os.makedirs(OUT, exist_ok=True)

FALLBACK = set()   # symbols whose latest close was repaired from meta (flagged in the output)
INDICES = {"^GSPC": "S&P 500", "^IXIC": "Nasdaq", "^NDX": "NDX", "^DJI": "Dow",
           "^RUT": "Russell 2000", "^SOX": "SOX", "^VIX": "VIX"}
ETFS = "SPY QQQ IWM DIA RSP XLK XLF XLE XLV XLY XLP XLI XLB XLU XLRE XLC SMH SOXX IGV XBI KRE ITA ARKK COPX TLT IEF SHY TIP HYG LQD GLD SLV USO IBIT ETHA SOXL".split()
STOCKS = {
 "半導體": "NVDA AMD AVGO MU SNDK WDC STX TSM INTC QCOM ARM MRVL AMAT LRCX KLAC ASML SMCI",
 "巨型股與軟體": "MSFT GOOGL AMZN META AAPL TSLA ORCL CRM NOW ADBE NFLX PLTR",
 "AI 基建與資安": "CRWV NBIS DELL ANET VRT CEG VST HPE ZS CRWD PANW NET OKTA SNOW ANT SPCX",
 "加密相關": "COIN MSTR HOOD CRCL RIOT IREN",
 "金融零售能源其他": "JPM GS BAC WMT COST HD UNH LLY XOM CVX BA CAT",
}
OTHER = {"DX-Y.NYB": "DXY", "EURUSD=X": "EUR/USD", "JPY=X": "USD/JPY", "TWD=X": "USD/TWD",
         "GC=F": "黃金(連續)", "SI=F": "白銀(連續)", "HG=F": "銅(連續)", "CL=F": "WTI(連續)",
         "BZ=F": "Brent(連續;注意換月)", "NG=F": "天然氣(連續)", "BTC-USD": "BTC", "ETH-USD": "ETH",
         "^TNX": "US10Y(Yahoo)", "^FVX": "US5Y(Yahoo)", "^TYX": "US30Y(Yahoo)"}

def chart(sym, rng="1y", interval="1d", prepost=False):
    q = f"range={rng}&interval={interval}" + ("&includePrePost=true" if prepost else "")
    u = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{q}"
    try:
        return json.loads(http_get(u))["chart"]["result"][0]
    except Exception as e:
        return {"error": str(e)}

def rows(res):
    """-> list of (date, o, h, l, c, v) in exchange local date."""
    if "error" in res or not res.get("timestamp"):
        return []
    off = res["meta"].get("gmtoffset", 0)
    q = res["indicators"]["quote"][0]
    out = []
    for i, ts in enumerate(res["timestamp"]):
        d = dt.datetime.fromtimestamp(ts + off, dt.timezone.utc).date().isoformat()
        out.append((d, q["open"][i], q["high"][i], q["low"][i], q["close"][i], q["volume"][i]))
    m = res["meta"]   # Yahoo sometimes leaves the newest daily bar's close empty: repair it from meta, and say so
    if out and out[-1][4] is None and m.get("regularMarketPrice"):
        d, o, h, l, c, v = out[-1]
        out[-1] = (d, o if o is not None else q["open"][-1], m.get("regularMarketDayHigh") or h,
                   m.get("regularMarketDayLow") or l, m["regularMarketPrice"], m.get("regularMarketVolume") or v)
        FALLBACK.add(res["meta"]["symbol"])
    return [r for r in out if r[4] is not None]

def regular_bars(sym):
    res = chart(sym, "5d", "5m", prepost=False)
    if "error" in res or not res.get("timestamp"):
        return None
    off = res["meta"].get("gmtoffset", 0)
    q = res["indicators"]["quote"][0]
    bars = [(i, dt.datetime.fromtimestamp(ts + off, dt.timezone.utc)) for i, ts in enumerate(res["timestamp"])]
    sel = [i for i, t in bars if t.date().isoformat() == DAY and q["close"][i] is not None]
    if not sel:
        return None
    return {"o": q["open"][sel[0]], "h": max(q["high"][i] for i in sel), "l": min(q["low"][i] for i in sel),
            "c": q["close"][sel[-1]], "v": sum(q["volume"][i] or 0 for i in sel)}

def stats(sym):
    import time
    res = chart(sym)
    for k in range(3):                      # retry when Yahoo rate-limits parallel calls
        if "error" not in res:
            break
        time.sleep(1.5 * (k + 1)); res = chart(sym)
    if "error" in res:
        return {"sym": sym, "error": res["error"][:80]}
    r = rows(res)
    if sym in FALLBACK:        # daily bar unfinished: rebuild O/H/L/C/V from regular-hours 5-minute bars (09:30 to 16:00 ET)
        reg = regular_bars(sym)
        if reg and r and r[-1][0] == DAY:
            r[-1] = (DAY, reg["o"], reg["h"], reg["l"], reg["c"], reg["v"])
    idx = {x[0]: i for i, x in enumerate(r)}
    if DAY not in idx or idx[DAY] == 0:
        return {"sym": sym, "error": f"no row for {DAY}"}
    i = idx[DAY]
    d, o, h, l, c, v = r[i]
    prev = r[i - 1][4]
    def base(pred):
        for x in reversed(r[:i]):
            if pred(x[0]):
                return x[4]
    day = dt.date.fromisoformat(DAY)
    week_start = day - dt.timedelta(days=day.weekday())
    fri = base(lambda s: dt.date.fromisoformat(s) < week_start)  # last close before this week
    prev_month = base(lambda s: s[:7] != DAY[:7])
    prev_year = base(lambda s: s[:4] != DAY[:4])
    vols = [x[5] for x in r[max(0, i - 20):i] if x[5]]
    return {"sym": sym, "open": o, "high": h, "low": l, "close": c, "prev": prev,
            "pct": (c / prev - 1) * 100,
            "wtd": (c / fri - 1) * 100 if fri else None,
            "mtd": (c / prev_month - 1) * 100 if prev_month else None,
            "ytd": (c / prev_year - 1) * 100 if prev_year else None,
            "vol": v, "vol_x20": (v / (sum(vols) / len(vols))) if vols and v else None}

def pct(x, nd=2):
    return "n/a" if x is None else f"{x:+.{nd}f}%"

def num(x, nd=2):
    return "n/a" if x is None else f"{x:,.{nd}f}"

DEC = {"EURUSD=X": 4, "JPY=X": 3, "TWD=X": 3, "DX-Y.NYB": 3}   # decimals for FX-like symbols

def table(title, syms, names=None, volume=False):
    with ThreadPoolExecutor(3) as ex:
        res = list(ex.map(stats, syms))
    head = "| 代號 | 開 | 高 | 低 | 收 | 日 % | 週累計 | 12 月累計 | 年初至今 |" + (" 量(倍)|" if volume else "")
    sep = "|---|---|---|---|---|---|---|---|---|" + ("---|" if volume else "")
    lines = [f"### {title}", "", head, sep]
    for s in res:
        n = (names or {}).get(s["sym"], s["sym"]) + ("†" if s["sym"] in FALLBACK else "")
        if "error" in s:
            lines.append(f"| {n} | 查不到({s['error']}) |" + " |" * 8)
            continue
        nd = DEC.get(s["sym"], 2)
        lines.append(f"| {n} | {num(s['open'], nd)} | {num(s['high'], nd)} | {num(s['low'], nd)} | **{num(s['close'], nd)}** | "
                     f"**{pct(s['pct'])}** | {pct(s['wtd'])} | {pct(s['mtd'])} | {pct(s['ytd'])} |"
                     + (f" {num(s['vol_x20'])} |" if volume else ""))
    if any(x["sym"] in FALLBACK for x in res):
        lines.append("\n†:Yahoo 日線最新一根尚未定稿,已改用正規盤(09:30 至 16:00 ET)5 分鐘棒重建開 / 高 / 低 / 收 / 量(收盤 = 最後一根 5 分鐘棒收盤價,可能與官方收盤競價價有小差)。")
    return "\n".join(lines), res

def treasury():
    y = DAY[:4]
    u = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
         f"{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
    rows_ = list(csv.DictReader(io.StringIO(http_get(u))))
    want = dt.date.fromisoformat(DAY).strftime("%m/%d/%Y")
    cur = next((r for r in rows_ if r["Date"] == want), None)
    prv = rows_[rows_.index(cur) + 1] if cur and rows_.index(cur) + 1 < len(rows_) else None
    if not cur:
        return "### Treasury 官方殖利率\n\n查不到(CSV 尚無該日列)\n", None
    cols = ["1 Mo", "3 Mo", "6 Mo", "1 Yr", "2 Yr", "3 Yr", "5 Yr", "7 Yr", "10 Yr", "20 Yr", "30 Yr"]
    lines = ["### Treasury 官方 par 殖利率(home.treasury.gov CSV,A)", "",
             "| 日期 | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
    for r in ([prv] if prv else []) + [cur]:
        lines.append(f"| {r['Date']} | " + " | ".join(r[c] for c in cols) + " |")
    if prv:
        lines.append("| 變動(bp) | " + " | ".join(f"{(float(cur[c]) - float(prv[c])) * 100:+.0f}" for c in cols) + " |")
    lines.append(f"\n2s10s = {(float(cur['10 Yr']) - float(cur['2 Yr'])) * 100:.0f}bp")
    return "\n".join(lines), cur

def headlines():
    feeds = {"CNBC Top": "https://www.cnbc.com/id/100003114/device/rss/rss.html",
             "CNBC Markets": "https://www.cnbc.com/id/20910258/device/rss/rss.html",
             "Yahoo Finance": "https://finance.yahoo.com/news/rssindex"}
    items = []
    for name, u in feeds.items():
        try:
            root = ET.fromstring(http_get(u))
            for it in root.iter("item"):
                t = (it.findtext("title") or "").strip()
                p = (it.findtext("pubDate") or "").strip()
                dsc = re.sub(r"<[^>]+>", "", it.findtext("description") or "").strip()[:240]
                items.append({"src": name, "title": t, "pub": p, "desc": dsc})
        except Exception as e:
            items.append({"src": name, "title": f"(抓取失敗:{e})", "pub": "", "desc": ""})
    return items

def main():
    parts, raw = [], {"day": DAY}
    t, raw["indices"] = table("六大指數與 VIX(Yahoo 日線)", list(INDICES), INDICES)
    parts.append(t)
    t, raw["etfs"] = table("類股與主題 ETF(Yahoo 日線)", ETFS, volume=True)
    parts.append(t)
    raw["stocks"] = {}
    for grp, syms in STOCKS.items():
        t, raw["stocks"][grp] = table(f"個股:{grp}(Yahoo 日線)", syms.split(), volume=True)
        parts.append(t)
    t, raw["other"] = table("匯率、商品、加密與殖利率(Yahoo,連續合約已知有換月與取樣時點差異)", list(OTHER), OTHER)
    parts.append(t)
    t, raw["treasury"] = treasury()
    parts.append(t)
    # Oracle extended-hours path, only for the day
    orcl = chart("ORCL", "5d", "5m", prepost=True)
    raw["orcl_5m"] = [[r[0], r[4]] for r in []]
    if "error" not in orcl:
        off = orcl["meta"].get("gmtoffset", 0)
        q = orcl["indicators"]["quote"][0]
        raw["orcl_5m"] = [[dt.datetime.fromtimestamp(ts + off, dt.timezone.utc).strftime("%m-%d %H:%M"), q["close"][i]]
                          for i, ts in enumerate(orcl["timestamp"]) if q["close"][i] is not None]
    raw["headlines"] = headlines()
    json.dump(raw, open(os.path.join(OUT, "us.json"), "w"), ensure_ascii=False, indent=1, default=str)
    open(os.path.join(OUT, "us_tables.md"), "w").write("\n\n".join(parts) + "\n")
    print(f"wrote {OUT}/us.json and us_tables.md; headlines={len(raw['headlines'])}")

if __name__ == "__main__":
    main()
