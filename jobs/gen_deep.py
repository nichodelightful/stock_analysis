"""Deep-dive earnings analysis for ONE ticker with Claude (Sonnet 5.5), in several focused calls.
Generalised from gen_orcl_deep.py.  Usage (one ticker at a time):

  ANTHROPIC_API_KEY=... python3 gen_deep.py CIEN [--event "FQ4 FY26, reported 12/10 pre-market"] [--dry-run]

Output: jobs/out/<ticker>_deep.md   (not committed or uploaded by this script)

Inputs
  1. Primary documents you drop into jobs/inputs/<ticker>/  (pdf, txt, md, html): press release, 10-Q / 10-K,
     call transcript, earlier quarters.  They are sent to the model as-is.  This is where depth comes from.
  2. Optional jobs/inputs/<ticker>/metrics.json  (numbers YOU copy from the documents; ratios are computed in code):
       {"values": {"rev": 1797.6, "rev_prev": 1355.0, "capex": 120.0},
        "ratios": [{"name": "revenue growth %", "expr": "(rev/rev_prev-1)*100"}]}
  3. Automatically: lines about the ticker from this repo's earlier reports (second-hand, already graded),
     Yahoo daily prices, peer moves, RSS headlines that mention the ticker.
The model never does arithmetic: every ratio comes from the code.  Without documents the analysis is limited
to the second-hand facts and says so in the 誠實標註."""
import argparse, ast, base64, glob, json, operator, os, re, sys, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from common import claude_stream, http_get, MODEL

ap = argparse.ArgumentParser()
ap.add_argument("ticker")
ap.add_argument("--event", default="", help='short free text, e.g. "FQ4 FY26, reported 2026-12-10 before the open"')
ap.add_argument("--peers", default="", help="comma list overriding default peers")
ap.add_argument("--max-tokens", type=int, default=16000, help="per call output ceiling")
ap.add_argument("--depth", choices=["base", "max"], default="max", help="base = 5 sections; max = 10 sections + red-team + fact-check")
ap.add_argument("--thinking", type=int, default=0, help="extended-thinking token budget per call (0 = off), e.g. 8000")
ap.add_argument("--max-hits", type=int, default=400, help="how many repo lines about the ticker to include")
ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()
T = a.ticker.upper()
here = os.path.dirname(__file__)
repo = os.path.dirname(here)
indir = os.path.join(here, "inputs", T.lower())
os.makedirs(indir, exist_ok=True)

PEERS = {
    "CIEN": "LITE COHR ANET AVGO MRVL CRDO", "AVGO": "NVDA MRVL AMD TSM ARM CRDO",
    "HIMS": "LLY UNH HOOD", "PL": "SPCX ASTS RKLB", "MRVL": "AVGO NVDA CRDO ALAB ARM AMD",
    "NTAP": "DELL HPE WDC STX SMCI", "SNPS": "CDNS NVDA ARM MSFT", "ADBE": "CRM NOW MSFT GOOGL IGV",
}
peers = (a.peers.split(",") if a.peers else PEERS.get(T, "SPY QQQ").split())

# ---- 1. second-hand facts about the ticker from this repo's reports --------------------------------------
hits = []
pat = re.compile(rf"(?<![A-Za-z]){re.escape(T)}(?![A-Za-z])")
for f in sorted(glob.glob(os.path.join(repo, "2026-*", "*", "US_PostMarket.md"))):
    for ln, line in enumerate(open(f, errors="replace"), 1):
        if pat.search(line):
            hits.append(f"[{os.path.relpath(f, repo)}:{ln}] {line.strip()[:1500]}")
facts = "\n".join(hits[-a.max_hits:]) or "(本庫美股報告沒有此代號的資料)"

# ---- 2. documents -------------------------------------------------------------------------------------------
blocks, labels = [], []
for f in sorted(glob.glob(os.path.join(indir, "*"))):
    name = os.path.basename(f)
    ext = name.lower().rsplit(".", 1)[-1]
    if name in ("metrics.json", "README.txt"):
        continue
    if ext == "pdf":
        blocks.append({"type": "document", "title": name, "source": {"type": "base64", "media_type": "application/pdf",
                       "data": base64.b64encode(open(f, "rb").read()).decode()}})
    elif ext in ("txt", "md", "html", "htm"):
        t = open(f, errors="replace").read()
        if ext in ("html", "htm"):
            t = re.sub(r"<(script|style).*?</\1>", " ", t, flags=re.S)
            t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t))
        blocks.append({"type": "text", "text": f"### 文件:{name}\n{t[:200000]}"})
    else:
        continue
    labels.append(name)

# ---- 3. ratios computed in code (safe arithmetic only) -------------------------------------------------------
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.Pow: operator.pow, ast.USub: operator.neg}
def safe_eval(expr, env):
    def ev(n):
        if isinstance(n, ast.Expression): return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)): return n.value
        if isinstance(n, ast.Name): return env[n.id]
        if isinstance(n, ast.BinOp) and type(n.op) in OPS: return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS: return OPS[type(n.op)](ev(n.operand))
        raise ValueError(f"unsupported expression: {expr}")
    return ev(ast.parse(expr, mode="eval"))

computed, values = {}, {}
mp = os.path.join(indir, "metrics.json")
if os.path.exists(mp):
    spec = json.load(open(mp))
    values = spec.get("values", {})
    for r in spec.get("ratios", []):
        try:
            computed[r["name"]] = round(safe_eval(r["expr"], values), 4)
        except Exception as e:
            computed[r["name"]] = f"計算失敗:{e}"
cblock = json.dumps({"values": values, "computed_ratios": computed}, ensure_ascii=False, indent=1) if values else "(未提供 metrics.json:沒有程式計算的比率;不得自行心算)"

# ---- 4. prices, peers, headlines -----------------------------------------------------------------------------
def daily(sym):
    try:
        r = json.loads(http_get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=1y&interval=1d"))["chart"]["result"][0]
        q = r["indicators"]["quote"][0]; off = r["meta"].get("gmtoffset", 0)
        import datetime as dt
        return [(dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date().isoformat(), q["close"][i], q["volume"][i])
                for i, t in enumerate(r["timestamp"]) if q["close"][i] is not None]
    except Exception:
        return []
rows = daily(T)
price_ctx = "(查不到)"
if rows:
    closes = [x[1] for x in rows]
    last10 = [{"date": d, "close": round(c, 2), "pct": round((c / rows[i - 1][1] - 1) * 100, 2) if i else None, "vol_M": round((v or 0) / 1e6, 1)}
              for i, (d, c, v) in list(enumerate(rows))[-10:]]
    price_ctx = json.dumps({"last_10_sessions": last10, "52w_high_close": round(max(closes), 2), "52w_low_close": round(min(closes), 2),
                            "last_vs_52w_high_pct": round((closes[-1] / max(closes) - 1) * 100, 2)}, ensure_ascii=False)
def peer_pct(sym):
    r = daily(sym)
    return sym, (round((r[-1][1] / r[-2][1] - 1) * 100, 2), r[-1][0]) if len(r) > 1 else None
with ThreadPoolExecutor(3) as ex:
    peer_ctx = {s: v for s, v in ex.map(peer_pct, peers)}
heads = ""
try:
    import xml.etree.ElementTree as ET
    items = []
    for u in ("https://www.cnbc.com/id/100003114/device/rss/rss.html", "https://www.cnbc.com/id/20910258/device/rss/rss.html"):
        for it in ET.fromstring(http_get(u)).iter("item"):
            t = (it.findtext("title") or "") + " " + re.sub(r"<[^>]+>", "", it.findtext("description") or "")
            if pat.search(t) or T.lower() in t.lower():
                items.append(f"- {it.findtext('pubDate')} | {(it.findtext('title') or '').strip()}")
    heads = "\n".join(items) or "(今日 RSS 無提及此代號的標題)"
except Exception as e:
    heads = f"(RSS 抓取失敗:{e})"

# ---- 5. prompts ---------------------------------------------------------------------------------------------------
SYSTEM = f"""你是繁體中文的美股研究員,為個人研究庫撰寫 {T} 的財報深度分析。規則:
1. 只能使用提供的:附件文件(若有)、本庫報告中的二手事實(已含等級)、程式計算的比率、價格與同業資料、標題。不得用外部知識補數字、日期、客戶名稱、產品或因果。沒有就寫「查不到」。
2. 附件文件(原文)優先於二手事實;兩者不一致時並列並指出,不選邊。事件日期與時段只能引用 --event 或文件所述。
3. 數字必須逐字取自資料;所有比率只能引用「程式計算」區塊,禁止自行心算或換算單位。
4. 解讀要標明依據(附件頁面 / 事實等級),並區分「事實」「公司說法」「我的推論」。不給目標價與買賣建議;情境只寫「需要觀察的條件」。
5. 不使用半形波浪號;區間用「至」。不得加入 Co-Authored-By 或 AI 署名。中性稱呼人物,不從姓名推測性別。
6. 文字精簡可核對,要點為主。"""

CTX = f"""## 標的:{T}
事件說明(使用者提供):{a.event or '(未提供)'}

## 本庫報告中與 {T} 相關的行(二手彙整,含檔名與行號,等級 B 至 C)
{facts}

## 程式計算(只能引用,不得重算)
{cblock}

## 價格(Yahoo 日線)與同業最新一日漲跌(代號: [漲跌 %, 日期])
{price_ctx}
{json.dumps(peer_ctx, ensure_ascii=False)}

## 今日 RSS 中提及 {T} 的標題(C)
{heads}

## 附件文件
{('、'.join(labels)) if labels else '(未提供;本次分析僅限上列二手事實與價格,深度有限,請在誠實標註中說明)'}
"""

SECTIONS = [
 ("A", "一、財報品質", "損益與口徑:營收、獲利對共識與前期的變化(只引用資料中有的數字)、一次性項目與口徑差異(GAAP 與非 GAAP)、哪些是公司說法。"),
 ("B", "二、業務結構與需求", "分部或產品結構、需求驅動、客戶或合約能見度(僅限資料有提到者)、公司財測與其前提。"),
 ("C", "三、利潤率、現金流與資產負債", "毛利率與營業利益率、自由現金流、資本支出、債務與現金、庫藏股或股利;程式計算的比率原樣引用。"),
 ("D", "四、市場反應與同業", "事件後價格反應(以 Yahoo 日線與近 10 日資料為準)、量能、同業同日表現、1 年區間位置;區分事實與可能解讀,不得宣稱因果已證實。"),
 ("E", "五、情境與追蹤清單", "bull / base / bear 只寫『需要看到什麼』(指標與門檻,取自資料);列出下一份 10-Q / 10-K 與下季財報要核對的項目;不給價格。"),
]
if a.depth == "max":
    SECTIONS += [
     ("F", "六、細項與趨勢", "分部、產品、地區的細項數字與季對季、年對年趨勢(只用文件與資料中有的數字);指出資料缺口,不推算。"),
     ("G", "七、管理層說法與風險因子", "管理層(電話會議 / 新聞稿)對需求、供給、毛利率、資本配置的說法,與前期說法或本庫先前報告的對照;風險因子的新增或變動(若有文件)。逐條標示出處。"),
     ("H", "八、同業比較矩陣", "以提供的同業日漲跌與 52 週位置為基礎做比較表;說明該事件對同業的可能含意,但標示為推論,不得宣稱因果。"),
     ("I", "九、資本配置與會計品質", "股權激勵、庫藏股、股利、資本支出、應收與存貨、遞延收入、重大客戶集中度、訴訟或或有負債(僅限文件有提到者);沒有文件則逐項寫『查不到』。"),
     ("J", "十、反方論述與盲點", "站在懷疑者角度,列出此事件最可能被誤讀之處、與資料不一致或缺口、需要驗證的假設;每點附『驗證方法』(需要哪份文件或哪個數字)。不得給買賣建議。"),
    ]

def section_prompt(title, brief):
    return [*blocks, {"type": "text", "text": f"{CTX}\n\n## 任務\n只撰寫「{title}」這一章(Markdown,`## {title}` 開頭)。內容:{brief}\n要點為主,每個數字標來源(附件 / 等級 / 程式計算);最後一行列出本章仍『查不到』的項目。"}]

if a.dry_run:
    print(f"model={MODEL} ticker={T} calls={len(SECTIONS)+1+(1 if a.depth=="max" else 0)} attachments={labels or 'none'} repo_lines={len(hits)} "
          f"price_rows={len(rows)} peers={peer_ctx} ratios={len(computed)} ctx_chars={len(CTX)}")
    sys.exit(0)

parts = {}
for code, title, brief in SECTIONS:
    sys.stderr.write(f"\n[{T} {code}] {title}\n")
    parts[code], usage = claude_stream(SYSTEM, section_prompt(title, brief), max_tokens=a.max_tokens, thinking_budget=a.thinking)
    sys.stderr.write(f"  usage={usage}\n")

final_user = [{"type": "text", "text": (
    "以下是已寫好的五章。請只輸出四段,用標記分隔,標記獨占一行:\n<<<TITLE>>>\n(# 標題 + 粗體摘要,只引用章節內已有的數字)\n<<<HEADER>>>\n(`>` 引言 3 行:涵蓋、資料基準與限制〔列出附件文件名稱,或「未提供」〕、免責)\n"
    "<<<TLDR>>>\n(🎯 TL;DR 5 點,只引用章節內已有的數字)\n<<<NOTES>>>\n(⚠️ 誠實標註:來源等級、來源衝突、更正、查不到、自算〔列出程式計算的比率,若無則寫無〕、推論、來源;說明本文是否對照過原文文件)\n\n"
    + "\n\n".join(parts[c][:6000] for c, _, _ in SECTIONS))}]
tail, usage = claude_stream(SYSTEM, final_user, max_tokens=a.max_tokens, thinking_budget=a.thinking)
sys.stderr.write(f"  final usage={usage}\n")
factcheck = ""
if a.depth == "max":
    sys.stderr.write("\n[fact-check pass]\n")
    draft = "\n\n".join(parts[c] for c, _, _ in SECTIONS)
    fc_user = [*blocks, {"type": "text", "text": f"{CTX}\n\n## 待核對的分析草稿\n{draft}\n\n## 任務\n逐條核對草稿中的每一個數字與每一項事實性陳述:是否能在上方『附件文件、本庫二手事實、程式計算、價格與同業、標題』中找到?輸出 Markdown 表格 `| # | 草稿中的說法 | 出處(附件 / 本庫檔名:行號 / 程式計算 / 價格資料)| 判定(吻合 / 未見於資料 / 與資料不一致)| 備註 |`;表格後以條列整理『未見於資料』與『與資料不一致』的項目,並建議該如何更正。不得新增任何新數字。"}]
    factcheck, usage = claude_stream(SYSTEM, fc_user, max_tokens=a.max_tokens, thinking_budget=a.thinking)
    sys.stderr.write(f"  fact-check usage={usage}\n")
g = dict(re.findall(r"<<<(\w+)>>>\s*(.*?)(?=<<<\w+>>>|\Z)", tail, re.S))
doc = "\n\n".join([g.get("TITLE", "").strip(), g.get("HEADER", "").strip(), "---", g.get("TLDR", "").strip(), "---",
                   *[parts[c].strip() for c, _, _ in SECTIONS], "---", g.get("NOTES", "").strip()]
                   + (["---", "## 附錄:逐項事實核對(模型自查,需人工抽查)", factcheck.strip()] if factcheck else [])) + "\n"
doc = doc.replace("~", "至")
out = os.path.join(here, "out", f"{T.lower()}_deep.md")
open(out, "w").write(doc)
print(f"wrote {out}")
