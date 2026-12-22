"""Experiment: deep-dive Oracle FQ2 FY27 analysis with Claude (Sonnet 5.5), in several focused calls.

Depth comes from INPUTS, not from the prompt: put primary documents (10-Q, press release, call transcript,
earlier quarters) in jobs/inputs/orcl/ (see README.txt). Without them the analysis is limited to the graded
second-hand facts already in this repo and says so.

Ratios and sensitivities are computed HERE in code (from the facts block + optional metrics.json), never by the model.

Usage:
  python3 fetch_us.py 2026-12-15
  ANTHROPIC_API_KEY=... python3 gen_orcl_deep.py [--dry-run] [--max-tokens 8000]
Output: jobs/out/ORCL_deep.md   (not committed or uploaded by this script)"""
import argparse, base64, glob, json, os, re, sys, urllib.parse
from common import claude_stream, http_get, MODEL

ap = argparse.ArgumentParser()
ap.add_argument("--report-day", default="2026-12-14")
ap.add_argument("--reaction-day", default="2026-12-15")
ap.add_argument("--dry-run", action="store_true")
ap.add_argument("--max-tokens", type=int, default=8000)
a = ap.parse_args()

here = os.path.dirname(__file__)
repo = os.path.dirname(here)
indir = os.path.join(here, "inputs", "orcl")

# ---- 1. graded second-hand facts from this repo ------------------------------------------------
src = open(os.path.join(repo, "2026-12", f"12-{a.report_day[-2:]}", "US_PostMarket.md")).read()
m = re.search(r"### 4\.1 Oracle.*?(?=\n### 4\.2)", src, re.S)
facts = m.group(0) if m else sys.exit("Oracle section not found")

# ---- 2. optional primary documents -------------------------------------------------------------
blocks, labels = [], []
for f in sorted(glob.glob(os.path.join(indir, "*"))):
    name = os.path.basename(f)
    if name in ("README.txt", "metrics.json"):
        continue
    ext = name.lower().rsplit(".", 1)[-1]
    if ext == "pdf":
        blocks.append({"type": "document", "title": name,
                       "source": {"type": "base64", "media_type": "application/pdf",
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

# ---- 3. metrics computed in code (inputs are hand-copied from the facts block; edit/extend as needed) ----
M = {  # values in USD billions unless noted; source = facts block (B to C, second-hand)
    "rpo_now": 638.0, "rpo_prev_q": 664.0, "rpo_consensus_low": 689.0, "rpo_consensus_high": 692.0,
    "rev_now": 22.09, "rev_consensus": 21.32, "eps_adj": 2.04, "eps_consensus_mid": 1.885,
    "oci_now": 10.04, "oci_consensus": 9.08, "capex_q2": 31.0, "fcf_q2": -24.4,
    "capex_fy27_low": 90.0, "capex_fy27_high": 95.0, "rev_fy27_floor": 90.0,
    "ampere_gain_pretax": 2.7, "new_oci_contracts_q2": 42.0,
    "bridge_prepay": 40.0, "bridge_customer_hw": 45.0, "bridge_vendor": 25.0, "bridge_stated_total": 110.0,
    "debt_cnbc": 135.0, "debt_bloomberg": 124.5, "vendor_facility": 15.7, "vendor_rate": 0.055,
    "raised_q2": 20.0,
}
mp = os.path.join(indir, "metrics.json")
if os.path.exists(mp):
    M.update(json.load(open(mp)))
C = {   # computed here, so the model never does arithmetic
    "RPO q/q (bn)": M["rpo_now"] - M["rpo_prev_q"],
    "RPO q/q (%)": (M["rpo_now"] / M["rpo_prev_q"] - 1) * 100,
    "RPO vs consensus low (bn)": M["rpo_now"] - M["rpo_consensus_low"],
    "RPO vs consensus high (bn)": M["rpo_now"] - M["rpo_consensus_high"],
    "RPO vs consensus low (%)": (M["rpo_now"] / M["rpo_consensus_low"] - 1) * 100,
    "revenue beat (%)": (M["rev_now"] / M["rev_consensus"] - 1) * 100,
    "adj EPS beat vs mid (%)": (M["eps_adj"] / M["eps_consensus_mid"] - 1) * 100,
    "OCI beat (%)": (M["oci_now"] / M["oci_consensus"] - 1) * 100,
    "Q2 capex / revenue (x)": M["capex_q2"] / M["rev_now"],
    "Q2 FCF / revenue (x)": M["fcf_q2"] / M["rev_now"],
    "FY27 capex / revenue floor (x), low": M["capex_fy27_low"] / M["rev_fy27_floor"],
    "FY27 capex / revenue floor (x), high": M["capex_fy27_high"] / M["rev_fy27_floor"],
    "funding bridge sum (bn)": M["bridge_prepay"] + M["bridge_customer_hw"] + M["bridge_vendor"],
    "funding bridge sum vs stated (bn)": M["bridge_prepay"] + M["bridge_customer_hw"] + M["bridge_vendor"] - M["bridge_stated_total"],
    "debt gap CNBC vs Bloomberg (bn)": M["debt_cnbc"] - M["debt_bloomberg"],
    "vendor facility annual interest at stated rate (bn/yr)": M["vendor_facility"] * M["vendor_rate"],
}
# illustrative sensitivity, clearly labelled: FY27 2H FCF if capex were X bn higher (pure arithmetic, no forecast)
SENS = [{"extra_capex_bn": x, "2H_FY27_FCF_bn": -5.0 - x} for x in (0, 5, 10, 20)]
cblock = json.dumps({k: round(v, 3) for k, v in C.items()}, ensure_ascii=False, indent=1)

# ---- 4. price context (Yahoo daily) ---------------------------------------------------------------
def closes(sym):
    try:
        r = json.loads(http_get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=1y&interval=1d"))["chart"]["result"][0]
        q = r["indicators"]["quote"][0]
        return [c for c in q["close"] if c is not None]
    except Exception:
        return []
oc = closes("ORCL")
pctx = {}
if oc:
    pctx = {"last_close": round(oc[-1], 2), "52w_high_close": round(max(oc), 2), "52w_low_close": round(min(oc), 2),
            "drawdown_from_52w_high_close_pct": round((oc[-1] / max(oc) - 1) * 100, 2)}
raw = json.load(open(os.path.join(here, "data", a.reaction_day, "us.json")))
flat = {s["sym"]: s for g in raw["stocks"].values() for s in g if "sym" in s}
peers = {k: {"day_pct": round(flat[k]["pct"], 2)} for k in ("ORCL", "MSFT", "GOOGL", "AMZN", "META", "NVDA", "AVGO", "CRWV", "NBIS", "AMD", "NET")
         if k in flat and "pct" in flat[k]}
heads = "\n".join(f"- [{h['src']}] {h['pub']} | {h['title']}" for h in raw["headlines"]
                  if re.search(r"oracle|orcl|ellison|cloud|data cent|capex|openai|rpo|backlog", h["title"] + h["desc"], re.I))

# ---- 5. prompts ---------------------------------------------------------------------------------------
SYSTEM = """你是繁體中文的美股研究員,為個人研究庫撰寫 Oracle 財報深度分析。規則:
1. 只能使用提供的:附件文件(若有)、財報事實(二手、已含等級與並列衝突)、程式計算的比率、價格資料與標題。不得用外部知識補數字、日期、客戶名稱或因果。沒有就寫「查不到」。
2. 附件文件(原文)優先於二手事實;兩者不一致時並列並指出,不選邊。
3. 數字必須逐字取自資料;所有比率只能引用「程式計算」區塊,禁止自行心算。敏感度表為純算術,必須標明「非預測」。
4. 原因與解讀要標明依據(附件頁面 / 事實等級)並區分「事實」「公司說法」「我的推論」。不給目標價與買賣建議;情境只寫「需要觀察的條件」。
5. 不使用半形波浪號;區間用「至」。不得加入 Co-Authored-By 或 AI 署名。中性稱呼人物。
6. 文字精簡、可核對;段落以要點為主,表格以資料為準。"""

CTX = f"""## 財報事實(本庫 {a.report_day} 美股報告 4.1 節;B 至 C 二手彙整)
{facts}

## 程式計算的比率(單位:美元十億;只能引用,不得重算)
{cblock}
敏感度(純算術,非預測):{json.dumps(SENS)}

## 價格與同業資料(Yahoo;{a.reaction_day} 日漲跌)
ORCL 1 年收盤區間:{json.dumps(pctx, ensure_ascii=False)}
同業與相關個股日漲跌:{json.dumps(peers, ensure_ascii=False)}

## 相關標題(RSS,C)
{heads or '(無)'}

## 附件文件
{('、'.join(labels)) if labels else '(未提供;本次分析僅限上列二手事實,深度有限,請在誠實標註中說明)'}
"""

SECTIONS = [
 ("A", "一、財報品質", "損益與口徑:調整後 EPS 與 GAAP EPS 差異、Ampere 一次性利得的影響與占比、營收與 OCI 對共識的超出幅度、各業務線(軟體、服務、硬體)結構、哪些數字是公司說法而非審計數。"),
 ("B", "二、RPO 與合約風險", "RPO 季減與對共識差距、被移除合約的原因(出口管制規則)與重新簽約說法、新增合約量對照資本支出、客戶與合約集中度(僅限資料有提到者)、此項不確定性的觀察條件。"),
 ("C", "三、資金與信用", "資本支出、自由現金流、資金橋(三項加總是否等於所述)、債務並列(兩來源差距)、供應商額度利率與年利息、CDS 與債券利差、『已全額融資』說法的前提與可檢驗之處;敏感度表原樣引用。"),
 ("D", "四、市場反應與同業", f"12/14 盤後反應並列、{a.reaction_day} 日線反應與量能、同業與相關個股同日表現、1 年區間位置;區分事實與可能解讀,不得宣稱因果已證實。"),
 ("E", "五、情境與追蹤清單", "bull / base / bear 只寫『需要看到什麼』(指標與門檻,取自資料),附 10-Q 與下季需核對的項目清單;不給價格。"),
]

def section_prompt(code, title, brief):
    return [*blocks, {"type": "text", "text": f"{CTX}\n\n## 任務\n只撰寫「{title}」這一章(Markdown,`## {title}` 開頭)。內容:{brief}\n要點為主,每個數字標來源等級或『程式計算』;最後用一行列出本章仍『查不到』的項目。"}]

if a.dry_run:
    n_chars = len(CTX) + len(SYSTEM)
    print(f"model={MODEL} calls={len(SECTIONS)+1} ctx_chars={n_chars} attachments={labels or 'none'} computed_ratios={len(C)}")
    print(cblock)
    sys.exit(0)

parts = {}
for code, title, brief in SECTIONS:
    sys.stderr.write(f"\n[{code}] {title}\n")
    parts[code], usage = claude_stream(SYSTEM, section_prompt(code, title, brief), max_tokens=a.max_tokens)
    sys.stderr.write(f"  usage={usage}\n")

final_user = [{"type": "text", "text": (
    "以下是已寫好的五章內容。請只輸出三段,用標記分隔,標記獨占一行:\n<<<TITLE>>>\n(# 標題 + 粗體摘要)\n<<<HEADER>>>\n(`>` 引言 3 行:涵蓋、資料基準與限制〔列出附件文件或「未提供」〕、免責)\n"
    "<<<TLDR>>>\n(🎯 TL;DR 5 點,只引用章節中已有的數字)\n<<<NOTES>>>\n(⚠️ 誠實標註:來源等級、來源衝突、更正、查不到、自算〔列出程式計算的比率清單〕、推論、來源;並說明本文是否對照過原文文件)\n\n"
    + "\n\n".join(parts[c] for c, _, _ in SECTIONS))}]
tail, usage = claude_stream(SYSTEM, final_user, max_tokens=a.max_tokens)
sys.stderr.write(f"  final usage={usage}\n")
g = dict(re.findall(r"<<<(\w+)>>>\s*(.*?)(?=<<<\w+>>>|\Z)", tail, re.S))
doc = "\n\n".join([g.get("TITLE", "").strip(), g.get("HEADER", "").strip(), "---", g.get("TLDR", "").strip(), "---",
                   *[parts[c].strip() for c, _, _ in SECTIONS], "---", g.get("NOTES", "").strip()]) + "\n"
doc = doc.replace("~", "至")
out = os.path.join(here, "out", "ORCL_deep.md")
open(out, "w").write(doc)
print(f"wrote {out}")
