"""Opt-in Codex CLI feasibility checks. Never read, copy or print login secrets."""
import json
import hashlib
import time
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def cli():
    binary = shutil.which("codex.cmd" if os.name == "nt" else "codex")
    if not binary:
        raise RuntimeError("Codex CLI is missing")
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("OPENAI_", "CODEX_API_", "AZURE_OPENAI_"))}
    status = subprocess.run([binary, "login", "status"], capture_output=True, env=env,
                            timeout=20, text=True)
    if status.returncode or "Logged in using ChatGPT" not in status.stdout + status.stderr:
        raise RuntimeError("ChatGPT sign-in required. No API fallback.")
    return binary, env


def allowance(*, models=False):
    """Report quota windows only. Suppress raw RPC output and all account identifiers."""
    binary, env = cli()
    init = {"method": "initialize", "id": 1, "params": {
        "clientInfo": {"name": "local_pilot", "version": "0.1"}, "capabilities": {}}}
    query = {"method": "model/list", "params": {}, "id": 2} if models else {
        "method": "account/rateLimits/read", "id": 2}
    messages = [init, {"method": "initialized"}, query]
    with tempfile.TemporaryDirectory() as cwd:
        proc = subprocess.Popen([binary, "app-server"], cwd=cwd, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf8")
        import threading
        timer = threading.Timer(30, proc.kill)
        timer.start()
        try:
            for message in messages:
                proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
            for line in proc.stdout:
                response = json.loads(line)
                if response.get("id") != 2:
                    continue
                result = response.get("result") or {}
                if models:
                    return [(r["model"], r.get("inputModalities")) for r in result.get("data", [])
                            if r.get("isDefault")]
                buckets = result.get("rateLimitsByLimitId") or {"codex": result.get("rateLimits")}
                info = {}
                for name, row in buckets.items():
                    if not row:
                        continue
                    credit = row.get("credits") or {}
                    info[name] = dict(primary=row.get("primary"), secondary=row.get("secondary"),
                                      has_credits=credit.get("hasCredits"), unlimited=credit.get("unlimited"))
                return info
        finally:
            timer.cancel()
            proc.stdin.close()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stdout.close()
    raise RuntimeError("No Codex quota response")


def run_batch(prompt, schema, image, cache, validate, *, live=False, model=None,
              on_usage=None, reserve=10):
    """One guarded call or a local replay. Never retry or select a paid provider."""
    binary = shutil.which("codex.cmd" if os.name == "nt" else "codex")
    if not binary:
        raise RuntimeError("Codex CLI is missing")
    version = subprocess.check_output([binary,
                                       "--version"], text=True, stderr=subprocess.DEVNULL).strip()
    args = ["exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
            "--sandbox", "read-only", "--json", "--color", "never",
            "--output-schema", "response.json"]
    if model:
        args.extend(["-m", model])
    files = {}
    if isinstance(image, bytes):
        files["fixture.png"] = image
    else:
        for i, blob in enumerate(image):
            ext = "png" if blob.startswith(b"\x89PNG") else "jpg"
            files[f"frame{i}.{ext}"] = blob
    for name in files:
        args.extend(["-i", name])
    args.append("-")
    stamp = json.dumps([version, args, schema, prompt], sort_keys=True).encode()
    evidence = image if isinstance(image, bytes) else b"".join(hashlib.sha256(b).digest() for b in files.values())
    path = Path(cache) / (hashlib.sha256(stamp + evidence).hexdigest() + ".json")
    if path.exists():
        record = json.loads(path.read_text(encoding="utf8"))
        validate(record["answer"])
        return dict(record, cached=True, new_calls=0, new_tokens=0)
    if not live:
        raise RuntimeError("No cached result. Explicit --live required for a subscription call.")
    binary, env = cli()
    before = allowance().get("codex", {})
    used = [(before.get(w) or {}).get("usedPercent") for w in ("primary", "secondary")]
    if (before.get("has_credits") is not False or before.get("unlimited") is not False
            or not 10 <= reserve < 100
            or any(type(p) not in (float, int) or not 0 <= p < 100-reserve for p in used)):
        raise RuntimeError("Included allowance guard failed")
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        (work / "response.json").write_text(json.dumps(schema), encoding="utf8")
        for name, content in files.items():
            (work / name).write_bytes(content)
        start = time.perf_counter()
        try:
            proc = subprocess.run([binary, *args], input=prompt, text=True, encoding="utf8",
                                  capture_output=True, cwd=folder, env=env, timeout=150)
        except subprocess.TimeoutExpired:
            if on_usage:
                on_usage(None)
            raise
        elapsed = time.perf_counter() - start
    events = []
    for line in proc.stdout.splitlines():
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    turns = [e.get("usage") for e in events if e.get("type") == "turn.completed"]
    usage = None
    if turns and all(isinstance(u, dict) and all(type(u.get(k)) is int and u[k] >= 0
                     for k in ("input_tokens", "output_tokens")) for u in turns):
        usage = {k: sum(u.get(k, 0) or 0 for u in turns) for k in (
            "input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens",
            "cache_write_input_tokens")}
    if on_usage:
        on_usage(usage)
    if proc.returncode or not usage or any(e.get("type") == "turn.failed" for e in events):
        raise RuntimeError("CLI failed or usage unavailable")
    messages = [e["item"] for e in events if e["type"] == "item.completed"]
    if any(m["type"] not in ("agent_message", "reasoning") for m in messages):
        raise ValueError("Unexpected tool action")
    answer = json.loads([m["text"] for m in messages if m["type"] == "agent_message"][-1])
    validate(answer)
    record = dict(version=version, model=model or "CLI default", answer=answer, seconds=round(elapsed, 3),
                  usage=usage, before=before)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8") as f:
        json.dump(record, f)
    return dict(record, cached=False, new_calls=1,
                new_tokens=usage["input_tokens"] + usage["output_tokens"])


if __name__ == "__main__":
    print(json.dumps(allowance()))
