"""Exercise the Compose stack behind a local TLS terminator with Serve-style headers."""

import json
import ssl
import subprocess
from secrets import token_urlsafe
from uuid import uuid4

import httpx
import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from backend.integration.test_auth import credentials, error_code, run_cli
from backend.integration.test_compose import Stack
from backend.integration.test_profiles import data

ORIGIN = "https://dormeow.test"
HOST = "dormeow.test"
EDGE_CONFIG = """
events {}
http {
    access_log off;
    server {
        listen 8443 ssl;
        ssl_certificate /tls/cert.pem;
        ssl_certificate_key /tls/key.pem;
        location / {
            proxy_pass http://frontend:8080;
            proxy_set_header Host dormeow.test;
            proxy_set_header X-Forwarded-Proto https;
            proxy_set_header Upgrade $http_upgrade;
            proxy_set_header Connection $http_connection;
            proxy_http_version 1.1;
        }
        location /direct/ {
            proxy_pass http://backend:8000/;
            proxy_set_header Host dormeow.test;
            proxy_set_header X-Forwarded-Proto https;
        }
    }
}
"""


def edge_docker(*args):
    return subprocess.run(["docker", *args], check=True, text=True, capture_output=True, timeout=45).stdout.strip()


def new_member(stack, client, operator, operator_password):
    name, password = "tls-" + uuid4().hex, token_urlsafe(15)
    body = credentials(name, password)
    response = client.post(
        "/api/v1/auth/register", headers=csrf(client), json={**body, "password_confirmation": password},
    )
    assert response.status_code == 201
    account = response.json()
    run_cli(stack, "approve", "--admin", operator, account["id"], passwords=[operator_password])
    response = client.post("/api/v1/auth/login", headers=csrf(client), json=body)
    assert response.status_code == 200
    session_cookie = next(cookie for cookie in response.headers.get_list("set-cookie")
                          if cookie.startswith("dormeow_session="))
    assert all(attribute in session_cookie.lower() for attribute in ("secure", "httponly", "samesite=lax"))
    assert "domain=" not in session_cookie.lower()
    assert client.put("/api/v1/profiles/me", headers=csrf(client), json=data()).status_code == 200
    return account["id"]


def csrf(client):
    response = client.get("/api/v1/auth/csrf")
    assert response.status_code == 200
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def test_https_proxy_preserves_auth_wss_and_private_metrics(tmp_path):
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
         "-keyout", str(tmp_path / "key.pem"), "-out", str(tmp_path / "cert.pem")],
        check=True, capture_output=True, timeout=30,
    )
    (tmp_path / "nginx.conf").write_text(EDGE_CONFIG, encoding="ascii")
    tls = ssl.create_default_context(cafile=str(tmp_path / "cert.pem"))
    stack = Stack()
    stack.environment.update(AUTH_ALLOWED_ORIGIN=ORIGIN, AUTH_CSRF_SECRET=token_urlsafe(32))
    edge = f"{stack.project}-tls"
    started = False
    try:
        stack.compose("run", "--build", "--rm", "backend", "python", "-m", "backend.app.quotes.cli", "init-new")
        stack.compose("up", "-d", "--build", "--wait", "--wait-timeout", "120")
        stack.compose("up", "-d", "--no-deps", "prometheus")
        frontend_image = stack.environment.get("DORMEOW_FRONTEND_IMAGE", "dormeow-frontend:local")
        edge_docker(
            "run", "-d", "--rm", "--name", edge, "--user", "0", "--network", f"{stack.project}_app",
            "-p", "127.0.0.1::8443", "--mount", f"type=bind,source={tmp_path},target=/tls,readonly",
            "--entrypoint", "nginx", frontend_image, "-c", "/tls/nginx.conf", "-g", "daemon off;",
        )
        started = True
        address = edge_docker("port", edge, "8443/tcp")
        operator, operator_password = "tls-operator", token_urlsafe(15)
        run_cli(stack, "bootstrap-admin", operator, passwords=[operator_password] * 2)
        options = {"base_url": f"https://{address}", "headers": {"Host": HOST}, "verify": tls, "trust_env": False}
        with httpx.Client(**options) as a, httpx.Client(**options) as b:
            guest = a.get("/api/v1/auth/csrf")
            assert all(flag in guest.headers["set-cookie"].lower() for flag in ("secure", "httponly"))
            refused = a.post("/api/v1/auth/register", headers={
                "Origin": "http://127.0.0.1:8000", "X-CSRF-Token": guest.json()["csrf_token"],
            }, json={"login": "tls-guest", "password": "A-valid-test-password",
                     "password_confirmation": "A-valid-test-password"})
            assert error_code(refused, 403) == "CSRF_INVALID"
            spoofed = a.post("/direct/api/v1/auth/register", headers=csrf(a), json={
                "login": "tls-guest", "password": "A-valid-test-password",
                "password_confirmation": "A-valid-test-password",
            })
            assert error_code(spoofed, 403) == "CSRF_INVALID"
            assert a.get("/direct/metrics").status_code == 404
            assert a.get("/health").status_code == 200
            assert a.get("/metrics", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 404
            assert a.get("/api/v1/auth/me/").headers["location"] == f"{ORIGIN}/api/v1/auth/me"
            aid = new_member(stack, a, operator, operator_password)
            bid = new_member(stack, b, operator, operator_password)
            assert a.get("/api/v1/auth/me").json()["profile_completed"]
            quote = a.post("/api/v1/quotes", headers=csrf(a), json={"author_id": aid, "text": "TLS fixture"})
            assert quote.status_code == 201
            assert b.get("/api/v1/quotes/daily").json()["quote"]["id"] == quote.json()["id"]

            cookie = f"dormeow_session={b.cookies['dormeow_session']}"
            websocket_url = f"wss://{address}/ws/v1/finance"
            with pytest.raises(InvalidStatus) as rejected:
                with connect(websocket_url, origin="https://foreign.test", ssl=tls, proxy=None,
                             additional_headers={"Cookie": cookie}):
                    pytest.fail("wrong origin was accepted")
            assert rejected.value.response.status_code == 403

            with connect(
                websocket_url, origin=ORIGIN, ssl=tls, proxy=None,
                additional_headers={"Cookie": cookie},
            ) as socket:
                debt = a.post("/api/v1/finance/debts", headers={**csrf(a), "Idempotency-Key": str(uuid4())},
                              json={"counterparty_id": bid, "direction": "I_OWE", "amount": 10})
                assert debt.status_code == 201
                assert json.loads(socket.recv(timeout=5)) == {
                    "type": "finance.updated",
                    "pair_id": debt.json()["pair_id"],
                    "version": debt.json()["version"],
                }
    finally:
        try:
            if started:
                edge_docker("stop", edge)
        finally:
            stack.down()
