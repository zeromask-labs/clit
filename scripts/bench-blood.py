"""Compare fresh clit processes using an isolated profile and a fake v3 daemon."""
import argparse
from contextlib import contextmanager
from datetime import date, timedelta
import json
import os
from pathlib import Path
import platform
import socket
import sqlite3
import statistics
import subprocess
import tempfile
import threading
import time

BIN = Path(__file__).resolve().parents[1] / "bin"
CASES = {
    "version": ["--version"],
    "catalog": ["commands"],
    "send-preview": ["send", "me", "--text", "Hello", "--dry-run"],
    "history-socket": ["history", "-123", "--limit", "10"],
    "history-large": ["history", "-123", "--limit", "100"],
    "status": ["status"],
    "markdown-preview": ["send", "me", "--text", "**Hello**", "--format", "markdown", "--dry-run"],
    "html-preview": ["send", "me", "--text", "<b>Hello</b>", "--format", "html", "--dry-run"],
    "stats-list": ["stats", "list"],
}


@contextmanager
def mock_history(directory):
    replies = {}
    for limit, repeat in [(10, 16), (100, 400)]:
        reply = {"ok": True, "action": "history", "chat": -123, "ms": 0,
                 "messages": [{"id": i, "chat": -123, "text": "synthetic " * repeat}
                              for i in range(limit, 0, -1)]}
        replies[limit] = (json.dumps(reply, separators=(",", ":")) + "\n").encode()
    done = threading.Event()
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(directory / "clit.sock"))
        server.listen()
        server.settimeout(0.1)

        def serve():
            while not done.is_set():
                try:
                    conn, _ = server.accept()
                except socket.timeout:
                    continue
                with conn:
                    conn.settimeout(2)
                    with conn.makefile("rb") as stream:
                        req = json.loads(stream.readline(256 * 1024))
                    if (req["Op"], req["Target"]) != ("v3/history", "-123") or req["Limit"] not in replies:
                        raise ValueError("unexpected daemon request")
                    conn.sendall(replies[req["Limit"]])

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join()


def measure(binary, args, env, actions):
    start = time.perf_counter_ns()
    pid = os.posix_spawn(binary, [str(binary), *args], env, file_actions=actions)
    _, status, usage = os.wait4(pid, 0)
    elapsed = (time.perf_counter_ns() - start) / 1e6
    if status:
        raise RuntimeError(f"{binary} {args} failed with status {status}")
    rss = usage.ru_maxrss / (1024 ** 2 if platform.system() == "Darwin" else 1024)
    return elapsed, rss


def comparable_output(case, raw):
    if case == "version":
        return raw
    value = json.loads(raw)
    if case == "catalog":
        # Only the photo help changed. Still compare all command names, flags,
        # usage, effects and the other 133 descriptions.
        for command in value["commands"]:
            if (command["name"] == "media photo" and
                    command["description"] == "Send a JPEG, PNG, TIFF or TGA as a photo"):
                command["description"] = "Send a JPEG or PNG as a photo"
    return value


def check_daily_archive(raw, expected):
    result = json.loads(raw)
    if result["daily_points"] != len(expected):
        raise RuntimeError("incorrect import count")
    db = sqlite3.connect(Path(result["db"]).as_uri() + "?mode=ro", uri=True)
    try:
        actual = db.execute(
            "SELECT day, value FROM daily_stats WHERE chat_id=? AND source='tgstat' "
            "AND graph='views' AND series='views_count' ORDER BY day", (-1001234567890,)
        ).fetchall()
        if actual != expected:
            raise RuntimeError("imported daily rows differ from fixture")
    finally:
        db.close()


def run(programs, n, warmup, home):
    env = dict(os.environ, CLIT_HOME=str(home), CLIT_PROFILE="bench")
    directory = home / "bench"
    directory.mkdir(mode=0o700)
    # Seed a real SQLite archive for stats-list before the large import case.
    tg_file = home / "tg.json"
    tg_file.write_text(json.dumps({
        "status": "ok",
        "response": [{"period": "2026-01-01", "participants_count": 100}],
    }))
    subprocess.check_output([next(iter(programs)), "stats", "import-tgstat", "-1001234567890", "--file", str(tg_file)], env=env, timeout=5)
    large_file = home / "daily.json"
    daily = [((date(2016, 1, 1) + timedelta(days=i)).isoformat(), i) for i in range(3650)]
    large_file.write_text(json.dumps({
        "status": "ok",
        "response": [{"period": day, "views_count": count} for day, count in daily],
    }))
    cases = {**CASES, "stats-upsert": ["stats", "import-tgstat", "-1001234567890", "--file", str(large_file)]}
    results = {}
    with mock_history(directory), open(os.devnull, "r+b") as null:
        actions = [(os.POSIX_SPAWN_DUP2, null.fileno(), fd) for fd in (0, 1, 2)]
        for case, args in cases.items():
            output = []
            for index, program in enumerate(programs):
                if case == "stats-upsert":
                    # Check each writer on an empty database. A previous writer
                    # could otherwise leave correct rows behind for a no-op.
                    clean = dict(env, CLIT_PROFILE=f"verify{index}")
                    check_daily_archive(subprocess.check_output([program, *args], env=clean, timeout=5), daily)
                raw = subprocess.check_output([program, *args], env=env, timeout=5)
                output.append(comparable_output(case, raw))
            if len(output) == 2 and output[0] != output[1]:
                raise RuntimeError(f"output mismatch in {case}")
            samples = {p: [] for p in programs}
            for i in range(warmup + n):
                order = programs if i % 2 == 0 else reversed(programs)
                for binary in order:
                    sample = measure(binary, args, env, actions)
                    if i >= warmup:
                        samples[binary].append(sample)
            results[case] = {}
            for binary, pairs in samples.items():
                ms, rss = zip(*pairs)
                results[case][programs[binary]] = {
                    "median_ms": round(statistics.median(ms), 3),
                    "p95_ms": round(statistics.quantiles(ms, n=20, method="inclusive")[18], 3),
                    "median_peak_rss_mib": round(statistics.median(rss), 3),
                }
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--baseline", type=Path, default=None, help="Optional baseline binary to compare against")
    parser.add_argument("--candidate", type=Path, default=BIN / "clit")
    options = parser.parse_args()
    if options.runs < 2 or options.warmup < 0:
        parser.error("need at least two runs and nonnegative warmup")
    if options.baseline == options.candidate:
        parser.error("baseline and candidate must be different files")
    programs = {p: p.name for p in [options.baseline, options.candidate] if p is not None}
    if len(set(programs.values())) < len(programs):
        programs = {options.baseline: "baseline", options.candidate: "candidate"}
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="clit-bench-") as tmp:
        report = {"host": platform.platform(), "runs": options.runs, "warmup": options.warmup,
                  "bytes": {label: p.stat().st_size for p, label in programs.items()},
                  "cases": run(programs, options.runs, options.warmup, Path(tmp))}
        print(json.dumps(report, indent=2))
