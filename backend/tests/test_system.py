from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from backend.app.main import app
from backend.app.shared.infrastructure import readiness


@pytest.mark.parametrize("failed_module", [None, "auth", "finance", "quotes"])
def test_health_checks_all_databases(monkeypatch: pytest.MonkeyPatch, failed_module: str | None) -> None:
    engines = {module: MagicMock() for module in readiness.MODULES}
    if failed_module:
        engines[failed_module].connect.side_effect = OperationalError(
            "SELECT 1", None, Exception("private connection details")
        )
    monkeypatch.setattr(readiness, "get_engine", engines.__getitem__)

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == (503 if failed_module else 200)
    assert response.json() == {"status": "unavailable" if failed_module else "ok"}
    for module, engine in engines.items():
        engine.connect.assert_called_once_with()
        if module != failed_module:
            connection = engine.connect.return_value.__enter__.return_value
            assert str(connection.execute.call_args.args[0]) == "SELECT 1"


def test_openapi_describes_health_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get("/openapi.json")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    schema = response.json()
    assert schema["openapi"].startswith("3.")
    operation = schema["paths"]["/health"]["get"]
    assert operation["operationId"] == "health"
    assert set(operation["responses"]) == {"200", "503"}
