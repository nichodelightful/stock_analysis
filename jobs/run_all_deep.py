"""Run gen_deep.py for every ticker in the list, one after another (or a few at a time).
A failure in one ticker never stops the others; each run's console output goes to out/logs/<ticker>.log.

  export ANTHROPIC_API_KEY=...            # in your own shell
  python3 run_all_deep.py                  # all tickers, sequentially
  python3 run_all_deep.py --only CIEN AVGO
  python3 run_all_deep.py --skip HIMS --thinking 8000
  python3 run_all_deep.py --parallel 2     # two at a time (watch for rate limits)
  python3 run_all_deep.py --dry-run        # checks inputs only, no API calls, no cost

Outputs: jobs/out/<ticker>_deep.md ; token log: jobs/out/usage_log.jsonl (see usage_summary.py)."""
import argparse, collections, json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

JOBS = [  # (ticker, --event text; blank when the event date is not in our reports)
    ("CIEN", "FQ4 FY26,2026-12-10 美股盤前公布"),
    ("AVGO", "FQ4 FY26,2026-12-09 美股盤後公布"),
    ("HIMS", ""),
    ("PL",   "FQ3 FY26,2026-12-10 美股盤後公布"),
    ("MRVL", ""),
    ("NTAP", ""),
    ("SNPS", "FQ4 FY26,2026-12-08 美股盤後公布"),
    ("ADBE", "FQ4 FY26,2026-12-09 美股盤後公布"),
]

ap = argparse.ArgumentParser()
ap.add_argument("--only", nargs="*", default=[], help="run just these tickers")
ap.add_argument("--skip", nargs="*", default=[], help="skip these tickers")
ap.add_argument("--parallel", type=int, default=1)
ap.add_argument("--depth", choices=["base", "max"], default="max")
ap.add_argument("--thinking", type=int, default=0)
ap.add_argument("--max-tokens", type=int, default=16000)
ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()

here = os.path.dirname(os.path.abspath(__file__))
os.makedirs(os.path.join(here, "out", "logs"), exist_ok=True)
if not a.dry_run and not os.environ.get("ANTHROPIC_API_KEY"):
    sys.exit("ANTHROPIC_API_KEY is not set (export it in your own shell first).")

todo = [(t, e) for t, e in JOBS if (not a.only or t in a.only) and t not in a.skip]

def run(job):
    t, event = job
    cmd = [sys.executable, os.path.join(here, "gen_deep.py"), t, "--depth", a.depth,
           "--max-tokens", str(a.max_tokens)]
    if event:
        cmd += ["--event", event]
    if a.thinking:
        cmd += ["--thinking", str(a.thinking)]
    if a.dry_run:
        cmd.append("--dry-run")
    t0 = time.time()
    with open(os.path.join(here, "out", "logs", f"{t.lower()}.log"), "w") as log:
        rc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=here).returncode
    out = os.path.join(here, "out", f"{t.lower()}_deep.md")
    ok = rc == 0 and (a.dry_run or os.path.exists(out))
    print(f"{'OK ' if ok else 'FAIL'} {t:5s} {time.time()-t0:6.0f}s  "
          f"{'(dry-run)' if a.dry_run else out if ok else 'see out/logs/' + t.lower() + '.log'}", flush=True)
    return t, ok

print(f"{len(todo)} jobs: {', '.join(t for t, _ in todo)}  depth={a.depth} thinking={a.thinking} parallel={a.parallel}", flush=True)
with ThreadPoolExecutor(max(1, a.parallel)) as ex:
    results = list(ex.map(run, todo))
failed = [t for t, ok in results if not ok]
print(f"\ndone: {len(results)-len(failed)} ok, {len(failed)} failed" + (f" ({', '.join(failed)})" if failed else ""))

# token totals so far (from the local log written by every API call)
lp = os.path.join(here, "out", "usage_log.jsonl")
if os.path.exists(lp) and not a.dry_run:
    tot = collections.Counter()
    for line in open(lp):
        d = json.loads(line)
        for k in ("input_tokens", "output_tokens"):
            tot[k] += d.get(k, 0)
    print(f"usage_log total so far: input={tot['input_tokens']:,} output={tot['output_tokens']:,}  "
          f"(python3 usage_summary.py --in-price X --out-price Y for cost)")
