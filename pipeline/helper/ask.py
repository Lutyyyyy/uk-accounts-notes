"""ask.py CASES.jsonl OUT [workers] [how many]: asks each case through the logged-in `claude` command, no API key.

Runs alone, without the pipeline. Safe to stop and start again: answered cases are skipped. When the limit of the
subscription is reached it waits until the time the limit resets and goes on. It never uses extra paid usage by itself.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MODEL = "claude-haiku-5-5"
SYSTEM = """You read scans of UK company accounts. You copy what is printed and nothing else. Never guess, never calculate, never correct the company's own mistakes. If you cannot read something with certainty, say so: an honest "unreadable" is a good answer, a wrong answer does harm. Answer with one JSON object only, no other words."""
COMMAND = ["claude", "-p", "--model", MODEL, "--system-prompt", SYSTEM, "--tools", "", "--strict-mcp-config", "--setting-sources", "",
           "--disable-slash-commands", "--no-session-persistence", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
wait_until = 0.0
stop = threading.Event()
failed_in_a_row = 0
lock = threading.Lock()


def limit_reset(events):
    """The time the subscription limit resets, if this answer says that it is reached."""
    for event in events:
        info = event.get("rate_limit_info") or {}
        if event.get("type") == "rate_limit_event" and info.get("status") == "rejected":
            return float(info.get("resetsAt") or time.time() + 1800)
    return None


def ask(case, folder, out):
    global wait_until, failed_in_a_row
    target = out / f"{case['id']}.json"
    while not target.exists() and not stop.is_set():
        pause = wait_until - time.time()
        if pause > 0:
            time.sleep(min(pause, 60))
            continue
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                "data": base64.b64encode((folder / "pics" / name).read_bytes()).decode()}} for name in case["pics"]]
        message = {"type": "user", "message": {"role": "user", "content": content + [{"type": "text", "text": case["question"]}]}}
        try:
            run = subprocess.run(COMMAND, input=json.dumps(message) + "\n", capture_output=True, text=True, cwd=tempfile.gettempdir(), timeout=240)
        except subprocess.TimeoutExpired:
            print(case["id"], "FAILED: no answer in time", flush=True)
            return
        events = []
        for line in run.stdout.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        result = next((event for event in events if event.get("type") == "result"), None)
        if result and not result.get("is_error"):
            temporary = target.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            temporary.write_text(json.dumps({"id": case["id"], "answer": result["result"], "usage": result["usage"], "model": MODEL}))
            os.replace(temporary, target)
            with lock:
                failed_in_a_row = 0
            return
        reset = limit_reset(events)
        if reset:
            with lock:
                if reset + 60 > wait_until:
                    wait_until = reset + 60
                    print(time.strftime("%F %T"), "limit reached, waiting until", time.strftime("%F %T", time.localtime(wait_until)), flush=True)
            continue
        print(case["id"], "FAILED:", (run.stdout + run.stderr)[-200:].replace("\n", " "), flush=True)
        with lock:
            failed_in_a_row += 1
            if failed_in_a_row >= 20:       # logged out, no network: do not burn through all the cases
                stop.set()
        return


def main():
    source, out = Path(sys.argv[1]), Path(sys.argv[2])
    workers = int(sys.argv[3]) if len(sys.argv) > 3 else 5
    out.mkdir(parents=True, exist_ok=True)
    cases = [case for case in map(json.loads, source.open(encoding="utf-8")) if case.get("pics")]
    todo = [case for case in cases if not (out / f"{case['id']}.json").exists()]
    if len(sys.argv) > 4:
        todo = todo[:int(sys.argv[4])]
    print(time.strftime("%F %T"), len(cases), "cases,", len(todo), "to ask now", flush=True)
    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(lambda case: ask(case, source.parent, out), todo))
    print(time.strftime("%F %T"), "stopped after 20 failures in a row" if stop.is_set() else "done", len(list(out.glob("*.json"))), "answers", flush=True)


if __name__ == "__main__":
    main()
