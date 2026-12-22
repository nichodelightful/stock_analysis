"""Experiment: write the US post-market report for one day with Claude (Sonnet 5.5).
Tables come from fetch_us.py (built by code). The model writes only: title, header notes, TL;DR,
consequences section and the 誠實標註 footer, from the supplied data + RSS headlines.

Usage:
  python3 fetch_us.py 2026-12-15
  ANTHROPIC_API_KEY=... python3 gen_us_report.py 2026-12-15 [--dry-run] [--max-tokens 16000]
Output: jobs/out/<day>_US_PostMarket.md   (not committed or uploaded by this script)"""
import argparse, json, os, re, sys
from common import claude_stream, MODEL

ap = argparse.ArgumentParser()
ap.add_argument("day")
ap.add_argument("--dry-run", action="store_true")
ap.add_argument("--max-tokens", type=int, default=16000)
a = ap.parse_args()

here = os.path.dirname(__file__)
ddir = os.path.join(here, "data", a.day)
tables = open(os.path.join(ddir, "us_tables.md")).read()
raw = json.load(open(os.path.join(ddir, "us.json")))
heads = "\n".join(f"- [{h['src']}] {h['pub']} | {h['title']} | {h['desc']}" for h in raw["headlines"])

SYSTEM = """你是繁體中文的美股盤後研究員,為個人研究庫撰寫「美股盤後分析」。規則(必須全部遵守):
1. 只能使用使用者提供的資料表與標題清單;不得引用外部知識來補數字、財報內容、因果或日期。資料沒有就寫「查不到」。
2. 任何「原因」只能寫成「媒體 / 標題所列」並標等級:A 官方原始、B 主流媒體內文、C 標題 / 聚合 / 未驗證。本次只有標題,所以消息面最高為 C;不得宣稱因果已證實。
3. 數字必須與資料表逐字相符,不得自行心算新數字(例如不得自行推算貢獻點數、均線);需要時只引用表內已有的數字。
4. 格式:標題為「# 美股盤後分析 — YYYY/MM/DD(週X)」加粗體摘要;接著 `>` 區塊(涵蓋 / 資料基準 / 免責);「🎯 TL;DR」5 點;編號章節;最後「⚠️ 誠實標註」(來源等級、來源衝突、查不到、自算、推論、來源)。
5. 不得使用半形波浪號字元;區間用「至」,約略用「約」。不得加入任何 Co-Authored-By 或 AI 署名行。
6. 提到任何人時使用中性稱呼,不從姓名推測性別;不得提及未具名來源指涉特定個人的內容。
7. 文字要精簡、可核對;不要重複資料表內容;不要建議買賣。"""

USER = f"""交易日(美東):{a.day}
資料基準:以下資料由程式於執行當下從 Yahoo Finance chart、Treasury CSV、CNBC 與 Yahoo RSS 抓取(日線與標題)。
已知限制:Yahoo 最新一根日線若收盤欄為空,會以 chart meta 最後成交價補上並以 † 標示;連續期貨合約(黃金、Brent 等)可能換月;沒有 5 分鐘高低點時間、盤後行情(僅 ORCL)、選擇權、廣度、VIX 家族細項、Fed / 財報官方原文。

## 資料表(由程式產生,最終文件會原樣附在你的內容之後)
{tables}

## ORCL 5 分鐘價(含盤前盤後;時間為美東)
{json.dumps(raw.get('orcl_5m', [])[-60:], ensure_ascii=False)}

## 新聞標題清單(RSS,僅標題與摘要,等級 C)
{heads}

## 你要輸出的內容
請嚴格用下列標記分段輸出,標記獨占一行,不要輸出其他段落:
<<<TITLE>>>
(第一行:# 標題 + 粗體摘要,摘要只放資料表中的數字)
<<<HEADER>>>
(`>` 引言區塊 3 行:涵蓋、資料基準與限制、免責)
<<<TLDR>>>
(🎯 TL;DR 共 5 點,每點有粗體小標;指數表現、結構、個股驅動(僅標題層級)、利率商品加密、需追蹤項目)
<<<NEWS>>>
(「## 消息面(標題層級,C)」:依主題分組列出與今日行情相關的標題,每條註明來源與時間;不要編造內文)
<<<NOTES>>>
(「## ⚠️ 誠實標註」:來源等級、來源衝突(若資料表內有互相矛盾處才列)、更正(若無則寫無)、查不到、自算、推論、來源)
"""

if a.dry_run:
    print(f"model={MODEL} prompt_chars={len(USER)+len(SYSTEM)} tables_chars={len(tables)} headlines={len(raw['headlines'])}")
    sys.exit(0)

text, usage = claude_stream(SYSTEM, USER, max_tokens=a.max_tokens)
parts = dict(re.findall(r"<<<(\w+)>>>\s*(.*?)(?=<<<\w+>>>|\Z)", text, re.S))
missing = [k for k in ("TITLE", "HEADER", "TLDR", "NEWS", "NOTES") if k not in parts]
if missing:
    print("WARN: missing sections:", missing, file=sys.stderr)
doc = "\n\n".join([parts.get("TITLE", "").strip(), parts.get("HEADER", "").strip(), "---",
                   parts.get("TLDR", "").strip(), "---", "## 一、資料表(程式產生)", "", tables.strip(),
                   "---", parts.get("NEWS", "").strip(), "---", parts.get("NOTES", "").strip()]) + "\n"
if "~" in doc:
    doc = doc.replace("~", "至")
    print("note: replaced '~' characters", file=sys.stderr)
out = os.path.join(here, "out", f"{a.day}_US_PostMarket.md")
open(out, "w").write(doc)
print(f"wrote {out}  usage={usage}")
