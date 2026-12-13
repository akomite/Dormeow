"""Opt-in tests against a disposable Docker Compose project."""

import json
import os
import subprocess
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULES = ("auth", "finance", "quotes")
SCHEMA = {
    "auth": (
        {"users", "profiles", "sessions"},
        {"profiles:user_id:users:id", "sessions:user_id:users:id"},
    ),
    "finance": (
        {"financial_pairs", "financial_operations", "settlement_items", "idempotency_keys"},
        {
            "financial_operations:pair_id:financial_pairs:id",
            "settlement_items:settlement_id:financial_operations:id",
            "settlement_items:debt_id:financial_operations:id",
            "idempotency_keys:operation_id:financial_operations:id",
        },
    ),
    "quotes": ({"quotes", "daily_quote_state"}, {"daily_quote_state:quote_id:quotes:id"}),
}


class Stack:
    def __init__(self) -> None:
        self.project = f"dormeow-test-{uuid4().hex[:12]}"
        self.environment = os.environ.copy()
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#"):
                self.environment.pop(line.split("=", 1)[0], None)
        self.environment["DORMEOW_HTTP_PORT"] = "0"
        coverage_dir = os.environ.get("DORMEOW_INTEGRATION_COVERAGE")
        self.coverage_dir = Path(coverage_dir).resolve() / self.project if coverage_dir else None
        if self.coverage_dir is not None:
            self.environment["COMPOSE_FILE"] = os.pathsep.join(
                ("compose.yaml", "backend/integration/compose.coverage.yaml")
            )
            self.environment["DORMEOW_BACKEND_IMAGE"] = "dormeow-backend:integration-coverage"

    def compose(
        self, *arguments: str, input_text: str | None = None, expected_exit: int = 0,
    ) -> str:
        result = subprocess.run(
            ["docker", "compose", "--env-file", ".env.example", "-p", self.project, *arguments],
            cwd=ROOT,
            env=self.environment,
            input=input_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
        )
        assert result.returncode == expected_exit, f"{result.stdout}\n{result.stderr}"
        return (result.stdout if expected_exit == 0 else result.stderr).strip()

    def sql(self, database: str, sql: str) -> str:
        return self.compose(
            "exec", "-T", "db", "psql", "-XAt", "-v", "ON_ERROR_STOP=1",
            "-U", "postgres", "-d", database, "-c", sql,
        )

    def down(self) -> None:
        try:
            if self.coverage_dir is not None and self.compose("ps", "-a", "-q", "backend"):
                self.compose("stop", "backend")
                self.coverage_dir.mkdir(parents=True)
                self.compose("cp", "backend:/coverage/.", str(self.coverage_dir))
        finally:
            self.compose("down")

    def assert_health(self, expected_status: int, expected_body: dict[str, str]) -> None:
        address = self.compose("port", "frontend", "8080")
        deadline = monotonic() + 45
        last_response = None
        while monotonic() < deadline:
            try:
                with urlopen(f"http://{address}/health", timeout=10) as response:
                    last_response = response.status, json.load(response)
            except HTTPError as error:
                with error:
                    body = json.load(error) if error.headers.get_content_type() == "application/json" else None
                    last_response = error.code, body
            except (URLError, OSError) as error:
                last_response = str(error)
            if last_response == (expected_status, expected_body):
                return
            sleep(1)
        pytest.fail(f"Expected {expected_status} {expected_body}, got {last_response!r}")


@pytest.fixture(scope="module")
def stack():
    project = Stack()
    try:
        project.compose(
            "run", "--build", "--rm", "backend", "python", "-m",
            "backend.app.quotes.cli", "init-new",
        )
        project.compose("up", "-d", "--build", "--wait", "--wait-timeout", "120")
        project.assert_health(200, {"status": "ok"})
        yield project
    finally:
        project.down()


@pytest.mark.parametrize("module", MODULES)
def test_migrations_and_database_isolation(stack: Stack, module: str) -> None:
    database = f"dormeow_{module}"
    tables, foreign_keys = SCHEMA[module]

    assert stack.sql(database, "SELECT version_num FROM alembic_version") == f"0001_{module}"
    assert set(stack.sql(database, """
        SELECT tablename FROM pg_tables WHERE schemaname = 'public'
    """).splitlines()) == tables | {"alembic_version"}
    assert set(stack.sql(database, """
        SELECT k.table_name || ':' || k.column_name || ':' || c.table_name || ':' || c.column_name
        FROM information_schema.referential_constraints AS r
        JOIN information_schema.key_column_usage AS k
            ON (k.constraint_schema, k.constraint_name) = (r.constraint_schema, r.constraint_name)
        JOIN information_schema.constraint_column_usage AS c
            ON (c.constraint_schema, c.constraint_name) = (r.constraint_schema, r.constraint_name)
        WHERE k.table_schema = 'public'
    """).splitlines()) == foreign_keys

    for role in (f"{database}_app", f"{database}_migration"):
        assert stack.sql(database, f"""
            SELECT datname FROM pg_database WHERE has_database_privilege('{role}', datname, 'CONNECT')
        """) == database
    assert stack.sql(database, f"""
        SELECT has_schema_privilege('{database}_app', 'public', 'CREATE'),
               has_table_privilege('{database}_app', 'alembic_version', 'UPDATE')
    """) == "f|f"


def test_single_database_failure_and_recovery(stack: Stack) -> None:
    stack.sql("postgres", "ALTER DATABASE dormeow_finance ALLOW_CONNECTIONS false")
    try:
        stack.sql("postgres", """
            SELECT pg_terminate_backend(pid, 5000)
            FROM pg_stat_activity WHERE datname = 'dormeow_finance'
        """)
        stack.assert_health(503, {"status": "unavailable"})
    finally:
        stack.sql("postgres", "ALTER DATABASE dormeow_finance ALLOW_CONNECTIONS true")
    stack.assert_health(200, {"status": "ok"})


def test_openapi_is_served_by_backend_container(stack: Stack) -> None:
    address = stack.compose("port", "frontend", "8080")
    with urlopen(f"http://{address}/openapi.json", timeout=10) as response:
        assert response.status == 200
        assert set(json.load(response)["paths"]["/health"]["get"]["responses"]) == {"200", "503"}


def test_data_survives_database_container_replacement(stack: Stack) -> None:
    assert stack.sql("dormeow_quotes", """
        SELECT selection_reason FROM daily_quote_state
    """) == "EMPTY"
    assert stack.sql("dormeow_quotes", """
        SELECT has_table_privilege('dormeow_quotes_app', 'daily_quote_state', 'INSERT'),
               has_table_privilege('dormeow_quotes_app', 'daily_quote_state', 'DELETE')
    """) == "f|f"

    quote_id = uuid4()
    actor_id = uuid4()
    stack.sql("dormeow_quotes", f"""
        SET ROLE dormeow_quotes_app;
        INSERT INTO quotes (id, author_id, creator_id, text)
        VALUES ('{quote_id}', '{actor_id}', '{actor_id}', 'Synthetic persistence record');
        RESET ROLE;
    """)
    previous_container = stack.compose("ps", "-q", "db")
    stack.compose("restart", "db")
    stack.assert_health(200, {"status": "ok"})
    stack.compose("up", "-d", "--wait", "--force-recreate", "--no-deps", "db")
    assert stack.compose("ps", "-q", "db") != previous_container
    stack.assert_health(200, {"status": "ok"})
    assert stack.sql("dormeow_quotes", f"""
        SELECT text FROM quotes WHERE id = '{quote_id}'
    """) == "Synthetic persistence record"
