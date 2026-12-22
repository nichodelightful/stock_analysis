"""Shared helpers (stdlib only). Experiment code: no scheduling, no auto-publish."""
import json, os, sys, time, urllib.request, urllib.error

UA = "Mozilla/5.0"          # never put an email or personal info in the User-Agent
MODEL = "claude-sonnet-5-5"

def http_get(url, retries=2, timeout=30):
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:   # 403 etc: report, never bypass
            last = e
            time.sleep(1 + i)
    raise RuntimeError(f"GET failed {url}: {last}")

def claude_stream(system, user, max_tokens=16000, model=MODEL, thinking_budget=0):
    """Call the Messages API with streaming. Key comes from env ANTHROPIC_API_KEY only."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        sys.exit("ANTHROPIC_API_KEY is not set (export it in your own shell; do not paste it into chats or commit it).")
    body = json.dumps({
        "model": model, "max_tokens": max_tokens, "stream": True,
        "system": system, "messages": [{"role": "user", "content": user}],   # user may be a str or a list of content blocks
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body, method="POST",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"})
    if thinking_budget:   # extended thinking: max_tokens must exceed the budget; thinking text is not printed
        d = json.loads(body); d["thinking"] = {"type": "enabled", "budget_tokens": thinking_budget}
        d["max_tokens"] = max(max_tokens, thinking_budget + 4000); body = json.dumps(d).encode()
        req = urllib.request.Request(req.full_url, data=body, method="POST", headers=dict(req.header_items()))
    out, usage = [], {}
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                ev = json.loads(line[5:].strip())
                t = ev.get("type")
                if t == "content_block_delta" and ev["delta"].get("type") == "text_delta":
                    out.append(ev["delta"]["text"])
                    sys.stderr.write("."); sys.stderr.flush()
                elif t == "message_start":
                    usage.update(ev["message"].get("usage", {}))
                elif t == "message_delta":
                    usage.update(ev.get("usage", {}))
                    if ev["delta"].get("stop_reason") == "max_tokens":
                        sys.stderr.write("\n[WARN] stopped at max_tokens; raise --max-tokens\n")
                elif t == "error":
                    sys.exit(f"API error: {ev}")
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code}: {e.read().decode('utf-8','replace')[:500]}")
    sys.stderr.write("\n")
    try:   # keep a local usage log so token spend can be checked later
        os.makedirs(os.path.join(os.path.dirname(__file__), "out"), exist_ok=True)
        with open(os.path.join(os.path.dirname(__file__), "out", "usage_log.jsonl"), "a") as lf:
            lf.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "model": model, **{k: v for k, v in usage.items() if isinstance(v, int)}}) + "\n")
    except Exception:
        pass
    return "".join(out), usage
