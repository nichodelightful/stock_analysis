"""Experiment: write an Oracle FQ2 FY27 earnings note with Claude (Sonnet 5.5).
Inputs (all local): the Oracle section of the 12/14 US report in this repo (facts, already graded),
ORCL prices from fetch_us.py for the reaction day, and Oracle-related RSS headlines.

Usage:
  python3 fetch_us.py 2026-12-15        # needs us.json for the reaction day
  ANTHROPIC_API_KEY=... python3 gen_orcl.py [--dry-run] [--max-tokens 12000]
Output: jobs/out/ORCL_FQ2FY27.md   (not committed or uploaded by this script)"""
import argparse, json, os, re, sys
from common import claude_stream, MODEL

ap = argparse.ArgumentParser()
ap.add_argument("--report-day", default="2026-12-14", help="day whose US report holds the earnings facts")
ap.add_argument("--reaction-day", default="2026-12-15", help="day with the price reaction (data/<day>/us.json)")
ap.add_argument("--dry-run", action="store_true")
ap.add_argument("--max-tokens", type=int, default=12000)
a = ap.parse_args()

here = os.path.dirname(__file__)
repo = os.path.dirname(here)
src = open(os.path.join(repo, "2026-12", f"12-{a.report_day[-2:]}", "US_PostMarket.md")).read()
m = re.search(r"### 4\.1 Oracle.*?(?=\n### 4\.2)", src, re.S)
facts = m.group(0) if m else sys.exit("Oracle section not found in the report")
raw = json.load(open(os.path.join(here, "data", a.reaction_day, "us.json")))
orcl = next((s for g in raw["stocks"].values() for s in g if s.get("sym") == "ORCL"), {})
orcl = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in orcl.items()}   # no raw floats in the prompt
path = [[p[0], round(p[1], 2)] for p in raw.get("orcl_5m", []) if p[0][:5] in ("12-14", "12-15")]
heads = "\n".join(f"- [{h['src']}] {h['pub']} | {h['title']} | {h['desc']}" for h in raw["headlines"]
                  if re.search(r"oracle|orcl|ellison|cloud|data cent|ai capex|openai", h["title"] + h["desc"], re.I))

SYSTEM = """你是繁體中文的美股研究員,撰寫單一公司財報摘要(Markdown)。規則:
1. 只能使用使用者提供的「財報事實」、價格資料與標題;不得用外部知識補數字、日期或因果。沒有就寫「查不到」。
2. 「財報事實」已含來源等級(B / C)與衝突並列,必須保留這些並列與標註,不可選邊。
3. 數字必須逐字照抄,不得自行心算新數字(漲跌幅僅可引用資料給出的值)。
4. 原因只能寫成「媒體 / 標題所列」,不得宣稱因果已證實;不給買賣建議。
5. 不使用半形波浪號;區間用「至」。不得加入 Co-Authored-By 或 AI 署名。中性稱呼人物,不從姓名推測性別。
6. 格式:`#` 標題 + 粗體摘要;`>` 引言(涵蓋、資料基準、免責);🎯 TL;DR 5 點;編號章節(一、數字對共識 二、RPO 與合約 三、資本支出 / 現金流 / 融資 四、財測 五、盤後與隔日市場反應 六、需追蹤);最後 ⚠️ 誠實標註(來源等級、來源衝突、更正、查不到、推論、來源)。"""

USER = f"""## 財報事實(取自本庫 {a.report_day} 美股報告 4.1 節,等級 B 至 C,二手彙整,非公司原文)
{facts}

## ORCL 價格資料
- 反應日 {a.reaction_day} Yahoo 日線(日線未定稿時以正規盤 5 分鐘棒重建;5 分鐘價為每根棒的收盤價,非開盤價):{json.dumps(orcl, ensure_ascii=False)}
- 5 分鐘價(美東,含盤前盤後,僅 12/14 與 12/15):{json.dumps(path, ensure_ascii=False)}
- 備註:12/14 收盤 98.60(+1.46%);12/14 盤後 19:59 最後成交約 100.00(+1.4%)。

## 相關標題(RSS,C)
{heads or '(無符合標題)'}

請撰寫完整的 Oracle FQ2 FY27 財報摘要。文件最後的更正段請指出:此文的財報數字為二手彙整,未對照 Oracle 新聞稿與 10-Q 原文。"""

if a.dry_run:
    print(f"model={MODEL} prompt_chars={len(SYSTEM)+len(USER)} facts_chars={len(facts)} path_points={len(path)}")
    sys.exit(0)

text, usage = claude_stream(SYSTEM, USER, max_tokens=a.max_tokens)
text = text.replace("~", "至")
out = os.path.join(here, "out", "ORCL_FQ2FY27.md")
open(out, "w").write(text.strip() + "\n")
print(f"wrote {out} usage={usage}")
