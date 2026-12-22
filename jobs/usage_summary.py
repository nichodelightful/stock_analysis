"""Sum jobs/out/usage_log.jsonl.  Optional: pass USD prices per million tokens to estimate cost
(look them up on Anthropic's pricing page for the model; this script does not guess prices).
  python3 usage_summary.py                       # tokens only
  python3 usage_summary.py --in-price X --out-price Y"""
import argparse, collections, json, os
ap = argparse.ArgumentParser()
ap.add_argument("--in-price", type=float); ap.add_argument("--out-price", type=float)
a = ap.parse_args()
p = os.path.join(os.path.dirname(__file__), "out", "usage_log.jsonl")
tot, per_day, n = collections.Counter(), collections.defaultdict(collections.Counter), 0
for line in open(p):
    d = json.loads(line); n += 1
    for k in ("input_tokens", "output_tokens"):
        tot[k] += d.get(k, 0); per_day[d["ts"][:10]][k] += d.get(k, 0)
print(f"calls={n} input={tot['input_tokens']:,} output={tot['output_tokens']:,}")
for day, c in sorted(per_day.items()):
    print(f"  {day}: input={c['input_tokens']:,} output={c['output_tokens']:,}")
if a.in_price is not None and a.out_price is not None:
    print(f"estimated cost = ${tot['input_tokens']/1e6*a.in_price + tot['output_tokens']/1e6*a.out_price:.4f}")
