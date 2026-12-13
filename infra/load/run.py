"""Run the PR-14 course scenario against the dedicated localhost Compose project."""

import argparse
import json
import math
import os
import platform
import random
import re
import statistics
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_hex
from threading import Event, Lock, Thread
from time import monotonic, sleep, time
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://127.0.0.1:8014"
PROJECT = "dormeow-load-pr14"
USERS = 20
RAMP = 60
STEADY = 600
TOTAL = 720


def command(*args, input_text=None):
    result = subprocess.run(
        args, cwd=ROOT, input=input_text, text=True, encoding="utf-8", capture_output=True,
        timeout=120, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"{args[0]} command failed with exit {result.returncode}")
    return result.stdout.strip()


def compose(*args, input_text=None):
    return command("docker", "compose", "--env-file", ".env.example", "-p", PROJECT,
                   *args, input_text=input_text)


def percentile(values, fraction):
    return sorted(values)[math.ceil(len(values) * fraction) - 1] if values else None


def summarize(rows, duration):
    by_name = defaultdict(list)
    for row in rows:
        by_name[row[0]].append(row)
    by_name["all"] = rows
    result = {}
    for name, group in sorted(by_name.items()):
        statuses = Counter(status for _, _, _, status in group)
        times = [elapsed for _, _, elapsed, _ in group]
        errors = sum(count for status, count in statuses.items() if not status.startswith("2"))
        result[name] = {
            "requests": len(group), "rps": round(len(group) / duration, 3), "errors": errors,
            "error_percent": round(100 * errors / len(group), 3) if group else None,
            "statuses": dict(sorted(statuses.items())),
            "mean_ms": round(statistics.mean(times), 3) if times else None,
            "p50_ms": percentile(times, .5), "p95_ms": percentile(times, .95),
            "max_ms": max(times, default=None),
        }
    return result


class RequestError(Exception):
    pass


class Client:
    def __init__(self, user, record=None):
        self.user = user
        self.http = httpx.Client(base_url=ORIGIN, timeout=10, trust_env=False)
        self.record = record
        self.csrf_token = None

    def call(self, label, method, path, *, data=None, headers=None, expected=200):
        started = monotonic()
        status = "transport"
        try:
            response = self.http.request(method, "/api/v1" + path, json=data, headers=headers)
            status = str(response.status_code)
        except httpx.HTTPError:
            raise RequestError(f"{label}: transport") from None
        finally:
            if self.record is not None:
                self.record.append((label, started, round((monotonic() - started) * 1000, 3), status))
        if response.status_code != expected:
            if response.status_code in (401, 403):
                # A new token is obtained only for the next intention.
                self.csrf_token = None
            raise RequestError(f"{label}: {status}")
        return response.json() if expected != 204 else None

    def csrf(self):
        if self.csrf_token is None:
            self.csrf_token = self.call("auth.csrf", "GET", "/auth/csrf")["csrf_token"]
        return {"Origin": ORIGIN, "X-CSRF-Token": self.csrf_token}

    def login(self):
        user, password = self.user
        try:
            return self.call("auth.login", "POST", "/auth/login",
                             data={"login": user, "password": password}, headers=self.csrf())
        finally:
            self.csrf_token = None

    def mutation(self, label, method, path, *, data=None, expected=200, finance=False):
        headers = self.csrf()
        if finance:
            headers["Idempotency-Key"] = str(uuid4())
        return self.call(label, method, path, data=data, headers=headers, expected=expected)


def bootstrap(people):
    running = compose("ps", "-q", "frontend")
    frontend = command("docker", "inspect", "--format", "{{index .Config.Labels \"com.docker.compose.project\"}}", running)
    if frontend != PROJECT or compose("port", "frontend", "8080") != "127.0.0.1:8014":
        raise RuntimeError("Refusing to use a non-isolated Compose target")
    if httpx.get(ORIGIN + "/health", timeout=5, trust_env=False).json() != {"status": "ok"}:
        raise RuntimeError("The test stack is unavailable")
    seed = ROOT / "infra/load/seed.py"
    payload = json.dumps(["load-operator-" + token_hex(5), token_hex(12), people])
    result = compose("exec", "-T", "backend", "python", "-c", seed.read_text(encoding="utf-8"), input_text=payload)
    if result != str(USERS):
        raise RuntimeError("Preparation did not create exactly 20 users")
    ids = []
    for index, person in enumerate(people):
        client = Client(person)
        with client.http:
            identity = client.login()
            client.mutation("profile.put", "PUT", "/profiles/me", data={
                "display_name": f"Synthetic load user {index + 1:02d}",
                "phone": "+70000000001", "bank_name": "Synthetic bank",
            })
            active = client.call("auth.me", "GET", "/auth/me")
            if active["status"] != "ACTIVE" or not active["profile_completed"] or active["id"] != identity["id"]:
                raise RuntimeError("An account is not ready")
            ids.append(active["id"])
    if len(set(ids)) != USERS:
        raise RuntimeError("Duplicate synthetic users")
    return ids


def worker(index, user, own_id, peer_id, started, rows):
    rng = random.Random(index)
    begin = started + index * RAMP / USERS
    end = started + RAMP + STEADY + (USERS - index) * RAMP / USERS
    sleep(max(0, begin - monotonic()))
    client = Client(user, rows)
    pair = None
    owned_quote = None
    cycle = 0
    next_login = 0

    def rest(label, path):
        return client.call(label, "GET", path)

    def mutate_action(label, path, data=None, *, method="POST", status=201, finance=False):
        return client.mutation(label, method, path, data=data, expected=status, finance=finance)

    with client.http:
        while monotonic() < end:
            try:
                if monotonic() >= next_login:
                    client.login()
                    next_login = monotonic() + 75 + rng.uniform(0, 30)
                for label, path in (
                    ("auth.me", "/auth/me"), ("profile.users", "/users"),
                    ("profile.detail", "/users/" + peer_id), ("finance.pairs", "/finance/pairs"),
                    ("quotes.archive", "/quotes"), ("quotes.daily", "/quotes/daily"),
                ):
                    if monotonic() >= end:
                        return
                    rest(label, path)
                    sleep(min(max(0, end - monotonic()), rng.uniform(.35, .9)))
                if monotonic() >= end:
                    return
                choice = cycle % 8
                cycle += 1
                if pair and choice not in (0, 1):
                    current = rest("finance.pair", "/finance/pairs/" + pair)
                    rest("finance.operations", "/finance/pairs/" + pair + "/operations")
                else:
                    current = None
                if choice in (0, 1):
                    receipt = mutate_action("finance.debt", "/finance/debts", {
                        "counterparty_id": peer_id, "direction": "I_OWE", "amount": 10 + index,
                        "reason": "Synthetic shared expense",
                    }, finance=True)
                    pair = receipt["pair_id"]
                    if choice == 1:
                        mutate_action("finance.cancel", f"/finance/operations/{receipt['operation_id']}/cancel",
                                      status=200, finance=True)
                if choice == 3 and current and current["balance"] != "0":
                    mutate_action("finance.settle", "/finance/pairs/" + pair + "/settlements", {
                        "expected_version": current["version"], "expected_balance": current["balance"],
                    }, finance=True)
                if choice == 4:
                    quote = mutate_action("quotes.create", "/quotes", {
                        "author_id": own_id, "text": "Synthetic quote for course load",
                    })
                    owned_quote = quote["id"]
                elif choice == 5 and owned_quote:
                    mutate_action("quotes.edit", "/quotes/" + owned_quote,
                                  {"text": "Synthetic quote revised"}, method="PATCH", status=200)
                elif choice == 6 and owned_quote:
                    mutate_action("quotes.delete", "/quotes/" + owned_quote, method="DELETE", status=204)
                    owned_quote = None
            except RequestError:
                # The original response is recorded; the next cycle is a new intention.
                pass
            sleep(min(max(0, end - monotonic()), rng.uniform(1.0, 3.0)))


def monitor(stop, samples, ids):
    while not stop.is_set():
        try:
            lines = command("docker", "stats", "--no-stream", "--format",
                            "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}", *ids).splitlines()
            samples.append({"utc": datetime.now(UTC).isoformat(), "containers": lines})
        except RuntimeError:
            samples.append({"utc": datetime.now(UTC).isoformat(), "containers": None})
        stop.wait(20)


def prometheus(start, end, step=15):
    queries = {
        "up": 'up{job="dormeow"}',
        "ready": "dormeow_ready",
        "http_rps": "sum(rate(dormeow_http_requests_total[1m]))",
        "http_error_ratio": 'sum(rate(dormeow_http_requests_total{status=~"[45].."}[1m])) / clamp_min(sum(rate(dormeow_http_requests_total[1m])), 0.000001)',
        "http_p50_s": "histogram_quantile(0.5,sum by(le)(rate(dormeow_http_duration_seconds_bucket[1m])))",
        "http_p95_s": "histogram_quantile(0.95,sum by(le)(rate(dormeow_http_duration_seconds_bucket[1m])))",
        "ws_sockets": "dormeow_ws_connections",
        "ws_messages": "sum by(result)(increase(dormeow_ws_messages_total[1m]))",
        "ws_asgi_p95_s": "histogram_quantile(0.95,sum by(le)(rate(dormeow_ws_send_seconds_bucket[1m])))",
    }
    data = {}
    for name, query in queries.items():
        params = urlencode({"query": query, "start": start, "end": end, "step": step})
        try:
            raw = compose("exec", "-T", "prometheus", "wget", "-qO-",
                          "http://127.0.0.1:9090/api/v1/query_range?" + params)
            data[name] = json.loads(raw)["data"]["result"]
        except (RuntimeError, ValueError, KeyError):
            data[name] = None
    return data


def websocket_trial(people, ids):
    samples = []
    receipts = {}
    lock = Lock()
    stop = Event()
    receiver_failures = []

    def consume(ws, label, closing):
        while not stop.is_set() and not closing.is_set():
            try:
                event = json.loads(ws.recv(timeout=.2))
            except TimeoutError:
                continue
            except Exception:
                if not stop.is_set() and not closing.is_set():
                    receiver_failures.append(label)
                return
            if event.get("type") == "finance.updated":
                with lock:
                    samples.append((label, event["pair_id"], event["version"], monotonic()))

    with ExitStack() as stack:
        clients = [Client(person) for person in people[:2]]
        for client in clients:
            stack.enter_context(client.http)
            client.login()
        channels = []
        expected_labels = {"a0", "a1", "b0", "b1"}

        def open_channel(actor, label):
            cookie = clients[actor].http.cookies["dormeow_session"]
            ws = stack.enter_context(connect(
                ORIGIN.replace("http:", "ws:") + "/ws/v1/finance", origin=ORIGIN,
                additional_headers={"Cookie": "dormeow_session=" + cookie}, proxy=None,
            ))
            closing = Event()
            thread = Thread(target=consume, args=(ws, label, closing), daemon=True)
            thread.start()
            channels.append((ws, thread, closing))

        for actor, label in ((0, "a0"), (0, "a1"), (1, "b0"), (1, "b1")):
            open_channel(actor, label)
        for iteration in range(30):
            if iteration == 15:
                ws, thread, closing = channels[-1]
                closing.set()
                ws.close()
                thread.join(2)
                open_channel(1, "b2")
                expected_labels = {"a0", "a1", "b0", "b2"}
            actor = iteration % 2
            headers = clients[actor].csrf()
            headers["Idempotency-Key"] = str(uuid4())
            before = monotonic()
            receipt = clients[actor].call("finance.debt", "POST", "/finance/debts", headers=headers,
                                          data={"counterparty_id": ids[1 - actor], "direction": "I_OWE",
                                                "amount": 1, "reason": "Synthetic WS trial"}, expected=201)
            acknowledged = monotonic()
            receipts[(receipt["pair_id"], receipt["version"])] = (before, acknowledged, expected_labels.copy())
            sleep(.25)
        sleep(2)
        stop.set()
        for _, thread, _ in channels:
            thread.join(2)

    seen = set()
    early = duplicates = late = unexpected = 0
    ack_samples, upper_samples = [], []
    for label, pair_id, version, received in samples:
        command_key = (pair_id, version)
        if command_key not in receipts or label not in receipts[command_key][2]:
            unexpected += 1
            continue
        key = (command_key, label)
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        before, acknowledged, _ = receipts[command_key]
        upper = round((received - before) * 1000, 3)
        ack = round((received - acknowledged) * 1000, 3)
        early += ack < 0
        late += max(0, ack) > 2000
        ack_samples.append(ack)
        upper_samples.append(upper)
    expected = sum(len(labels) for _, _, labels in receipts.values())
    return {
        "confirmed_mutations": len(receipts), "expected": expected, "received": len(seen),
        "missing": expected - len(seen), "late": late, "duplicates": duplicates, "unexpected": unexpected,
        "before_http_ack": early, "ack_to_receive_ms": {"p50": percentile(ack_samples, .5), "p95": percentile(ack_samples, .95)},
        "request_to_receive_ms": {"p50": percentile(upper_samples, .5), "p95": percentile(upper_samples, .95)},
        "planned_reconnects": 1,
        "receiver_terminations": len(receiver_failures),
    }


def capture_websocket(output, people, ids):
    ws_begin = time()
    ws = websocket_trial(people, ids)
    ws_end = time()
    (output / "websocket.json").write_text(json.dumps(ws, indent=2) + "\n", encoding="utf-8")
    # Include the first scrape after the last delivery, even when the trial is short.
    sleep(6)
    return prometheus(ws_begin, ws_end + 6, step=1)


def main():
    global PROJECT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--project", default=PROJECT)
    parser.add_argument("--websocket-only", action="store_true",
                        help="Repeat the short WebSocket trial on a fresh isolated stack.")
    args = parser.parse_args()
    if not re.fullmatch(r"dormeow-load-[a-z0-9-]+", args.project):
        parser.error("Use a dedicated dormeow-load-* Compose project.")
    PROJECT = args.project
    args.output.mkdir(parents=True, exist_ok=False)
    people = [(f"load-{index:02d}-{token_hex(3)}", token_hex(12)) for index in range(USERS)]
    ids = bootstrap(people)
    if args.websocket_only:
        monitoring = capture_websocket(args.output, people, ids)
        (args.output / "monitoring.json").write_text(
            json.dumps({"websocket": monitoring}, indent=2) + "\n", encoding="utf-8",
        )
        print("Wrote WebSocket and monitoring evidence.", flush=True)
        return
    print(f"Prepared and verified {len(ids)} ACTIVE complete users. Starting 12-minute run.", flush=True)
    rows = [[] for _ in people]
    stats = []
    stop = Event()
    containers = [compose("ps", "-q", name) for name in ("backend", "db", "frontend")]
    observer = Thread(target=monitor, args=(stop, stats, containers), daemon=True)
    observer.start()
    started = monotonic() + 2
    epoch = time() + 2
    try:
        with ThreadPoolExecutor(max_workers=USERS) as pool:
            futures = [pool.submit(worker, i, user, ids[i], ids[(i + 1) % USERS], started, rows[i])
                       for i, user in enumerate(people)]
            for item in futures:
                item.result()
    finally:
        stop.set()
        observer.join()
    full = [row for group in rows for row in group if started <= row[1] < started + TOTAL]
    steady = [row for row in full if started + RAMP <= row[1] < started + RAMP + STEADY]
    summary = {
        "revision": args.revision, "users": USERS, "users_with_steady_requests": sum(
            any(started + RAMP <= item[1] < started + RAMP + STEADY for item in group) for group in rows
        ), "started_utc": datetime.fromtimestamp(epoch, UTC).isoformat(),
        "steady_start_utc": datetime.fromtimestamp(epoch + RAMP, UTC).isoformat(),
        "steady_end_utc": datetime.fromtimestamp(epoch + RAMP + STEADY, UTC).isoformat(),
        "full_seconds": TOTAL, "ramp_seconds": RAMP, "steady_seconds": STEADY,
        "host": {"os": platform.platform(), "python": platform.python_version(), "logical_cpus": os.cpu_count(),
                 "docker": command("docker", "info", "--format", "{{.ServerVersion}}|{{.NCPU}}|{{.MemTotal}}")},
        "full": summarize(full, TOTAL), "steady": summarize(steady, STEADY),
        "steady_rest_without_login": summarize([row for row in steady if row[0] != "auth.login"], STEADY)["all"],
    }
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"REST completed: {len(full)} requests. Starting separate WebSocket trial.", flush=True)
    evidence = {"steady": prometheus(epoch + RAMP, epoch + RAMP + STEADY), "docker_stats": stats}
    evidence_path = args.output / "monitoring.json"
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    evidence["websocket"] = capture_websocket(args.output, people, ids)
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print("Wrote aggregate REST, WebSocket and monitoring evidence.", flush=True)


if __name__ == "__main__":
    main()
