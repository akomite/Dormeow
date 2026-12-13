"""Exercise the release stack and restore only into fresh synthetic Compose volumes."""

import json
import subprocess
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from secrets import token_urlsafe
from time import monotonic, sleep
from urllib.parse import urlencode
from uuid import UUID

import httpx
import pytest

from backend.integration import test_compose
from backend.integration.test_auth import browser, login
from backend.integration.test_finance import (
    FIN,
    FIXTURE_PASSWORDS,
    debt,
    member,
    receipt,
)
from backend.integration.test_finance_ws import expect_event, open_socket
from backend.integration.test_quotes import add, created, daily, remove
from infra.backup import backup

stack = test_compose.stack
ROOT = test_compose.ROOT


def scrape(stack, query):
    url = "http://127.0.0.1:9090/api/v1/query?" + urlencode({"query": query})
    raw = stack.compose("exec", "-T", "prometheus", "wget", "-qO-", url)
    return json.loads(raw)["data"]["result"]


def test_release_proxy_and_dashboard(stack):
    password = token_urlsafe(24)
    stack.environment["GRAFANA_ADMIN_PASSWORD"] = password
    stack.environment["DORMEOW_GRAFANA_PORT"] = "0"
    stack.compose("up", "-d", "--no-deps", "prometheus", "grafana")
    try:
        stack.assert_health(200, {"status": "ok"})
        aid, a = member(stack, "Synthetic A")
        bid, b = member(stack, "Synthetic B")
        with closing(a), closing(b), open_socket(stack, b) as socket:
            for path in ("/", "/people", "/finance", "/quotes"):
                response = a.get(path)
                assert response.status_code == 200 and '<div id="root">' in response.text
            assert a.get("/api/unknown").status_code == 404
            assert a.get("/metrics").status_code == 404
            assert a.get("/health").json() == {"status": "ok"}
            assert a.get("/api/v1/users").status_code == 200
            assert a.get("/api/v1/users/00000000-0000-4000-8000-000000000000").status_code == 404
            expect_event(socket, receipt(debt(a, bid)))
            until = monotonic() + 35
            for query, value in (
                ('up{job="dormeow"}', 1),
                ("dormeow_ready", 1),
                ('dormeow_ws_messages_total{result="sent"}', 1),
                ("dormeow_ws_connections", 1),
                ("dormeow_ws_send_seconds_count", 1),
                ('dormeow_http_requests_total{route="/api/v1/users/{user_id}",status="404"}', 1),
            ):
                while True:
                    result = scrape(stack, query)
                    if result and float(result[0]["value"][1]) >= value:
                        assert str(aid) not in json.dumps(result) and str(bid) not in json.dumps(result)
                        break
                    if monotonic() > until:
                        pytest.fail("Prometheus did not observe " + query)
                    sleep(1)
        address = stack.compose("port", "grafana", "3000")
        with httpx.Client(base_url=f"http://{address}", auth=("admin", password), timeout=5) as grafana:
            for _ in range(25):
                try:
                    dashboard = grafana.get("/api/dashboards/uid/dormeow-operations")
                    if dashboard.status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                sleep(1)
            else:
                pytest.fail("Grafana dashboard did not become available")
            assert len(dashboard.json()["dashboard"]["panels"]) == 7
            result = grafana.get(
                "/api/datasources/proxy/uid/dormeow-prometheus/api/v1/query",
                params={"query": 'dormeow_ws_messages_total{result="sent"}'},
            )
            result.raise_for_status()
            assert float(result.json()["data"]["result"][0]["value"][1]) >= 1
    finally:
        stack.compose("stop", "grafana", "prometheus")


def restore_into_new_project(project, source):
    backup.verify(source)
    for service, archive, command in (
        ("db", "postgres.tar.gz",
         'test -z "$(ls -A "$PGDATA")"; tar -xzf - -C "$PGDATA"; chmod 0700 "$PGDATA"'),
        ("backend", "quote-journal.tar.gz",
         'dir=/var/lib/dormeow/quote-journal; test ! -e "$dir/head"; '
         'test ! -e "$dir/deletions.jsonl"; tar -xzf - -C "$dir"'),
    ):
        with (source / archive).open("rb") as stream:
            subprocess.run(
                ["docker", "compose", "--env-file", ".env.example", "-p", project.project,
                 "run", "--no-deps", "--rm", "-T", "--entrypoint", "/bin/sh", service, "-ec", command],
                cwd=ROOT, env=project.environment, stdin=stream, check=True, timeout=120,
                stdout=subprocess.DEVNULL,
            )


def test_coherent_backup_restore_and_failure(stack, tmp_path, monkeypatch):
    if stack.coverage_dir is not None:
        for key in ("COMPOSE_FILE", "DORMEOW_BACKEND_IMAGE"):
            monkeypatch.setenv(key, stack.environment[key])
    root = tmp_path / "sets"
    args = Namespace(
        output=root, env_file=ROOT / ".env.example", project=stack.project, version="test-pr13",
    )
    aid, a = member(stack, "Backup author")
    bid, b = member(stack, "Backup neighbor")
    with closing(a), closing(b):
        retained = created(add(a, aid, "Synthetic retained"))
        removed = created(add(a, aid, "Synthetic deleted"))
        assert remove(a, removed["id"]).status_code == 204
        pair = receipt(debt(a, bid))["pair_id"]
        assert daily(a)["id"] == retained["id"]
        old_cookie = a.cookies.get("dormeow_session")

        # Real smart-shutdown drain, with the final write committed after shutdown starts.
        address = stack.compose("port", "frontend", "8080")
        command = [
            "docker", "compose", "--env-file", ".env.example", "-p", stack.project,
            "exec", "-T", "db", "psql", "-U", "postgres", "-d", "dormeow_auth",
            "-v", "ON_ERROR_STOP=1", "-c",
            f"SET application_name='ops-drain'; BEGIN; SELECT pg_sleep(25); "
            f"UPDATE profiles SET display_name='Committed during drain' WHERE user_id='{UUID(str(aid))}'; COMMIT",
        ]
        writer = subprocess.Popen(command, cwd=ROOT, env=stack.environment, stdout=subprocess.DEVNULL)
        try:
            for _ in range(20):
                if stack.sql("postgres", "SELECT count(*) FROM pg_stat_activity "
                              "WHERE application_name='ops-drain' AND state='active'") == "1":
                    break
                sleep(.25)
            else:
                pytest.fail("Synthetic transaction was not active")
            with ThreadPoolExecutor(max_workers=1) as executor:
                capture = executor.submit(backup.snapshot, args)
                for _ in range(60):
                    if capture.done():
                        capture.result()
                        pytest.fail("Backup finished before the transaction drain was observed")
                    probe = subprocess.run(
                        ["docker", "compose", "--env-file", ".env.example", "-p", stack.project,
                         "exec", "-T", "db", "pg_isready", "-h", "127.0.0.1"],
                        cwd=ROOT, env=stack.environment, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, check=False, timeout=10,
                    )
                    if probe.returncode == 1 and writer.poll() is None:
                        break
                    sleep(.25)
                else:
                    pytest.fail(f"Did not observe PostgreSQL reject new sessions during drain ({address})")
                source = capture.result(timeout=150)
        finally:
            assert writer.wait(timeout=30) == 0

    manifest = backup.verify(source)
    assert manifest["deletion_journal_head"] != "0" * 64

    # A failed capture must leave the published bundle unchanged and restart the source.
    previous_compose = backup.compose

    def interrupted(args, *command, **options):
        if command[:1] == ("run",):
            raise backup.BackupError("synthetic destination failure")
        return previous_compose(args, *command, **options)

    with monkeypatch.context() as scoped:
        scoped.setattr(backup, "compose", interrupted)
        with pytest.raises(backup.BackupError, match="synthetic destination failure"):
            backup.snapshot(args)
    assert list(root.iterdir()) == [source]
    stack.assert_health(200, {"status": "ok"})

    restored = test_compose.Stack()
    try:
        restore_into_new_project(restored, source)
        with pytest.raises(subprocess.CalledProcessError):
            restore_into_new_project(restored, source)
        restored.compose("up", "-d", "--wait", "--no-build", "--wait-timeout", "120", "db")
        restored.sql("dormeow_auth", "DELETE FROM sessions")
        # Test-only credential replacement, before exposing the synthetic restored API.
        password = token_urlsafe(18)
        password_hash = FIXTURE_PASSWORDS.hash(password)
        restored.sql("dormeow_auth", f"UPDATE users SET password_hash='{password_hash}' WHERE id='{aid}'")
        restored.compose("up", "-d", "--wait", "--no-build", "--wait-timeout", "120")
        restored.assert_health(200, {"status": "ok"})
        with closing(browser(restored)) as client:
            client.cookies.set("dormeow_session", old_cookie)
            assert client.get("/api/v1/auth/me").status_code == 401
            client.cookies.clear()
            username = restored.sql("dormeow_auth", f"SELECT login FROM users WHERE id='{aid}'")
            assert login(client, username, password).status_code == 200
            assert client.get("/api/v1/auth/me").json()["profile"]["display_name"] == "Committed during drain"
            assert client.get(f"{FIN}/pairs/{pair}").json()["counterparty"]["id"] == str(bid)
            assert daily(client)["id"] == retained["id"]
            assert client.get("/api/v1/quotes/" + removed["id"]).status_code == 404
            assert client.get("/api/v1/quotes").json()["items"][0]["id"] == retained["id"]
    finally:
        assert restored.project.startswith("dormeow-test-")
        restored.down()
