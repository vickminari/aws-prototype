import inspect

from sqlalchemy.exc import OperationalError

from app.controllers import health_controller
from app.dependencies import get_db


class UnavailableSession:
    """Sessão falsa que simula o banco fora do ar em qualquer consulta."""

    def execute(self, *args, **kwargs):
        raise OperationalError("SELECT 1", {}, ConnectionRefusedError("banco fora do ar"))


def test_health_returns_200_with_status_and_db_ok(client):
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


def test_health_with_database_unavailable_returns_503(app, client):
    app.dependency_overrides[get_db] = lambda: UnavailableSession()

    response = client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Banco de dados indisponível",
        "code": "DATABASE_UNAVAILABLE",
    }


def test_health_live_returns_200_with_database_unavailable(app, client):
    """Health check do ALB (ADR-027): não pode depender do banco."""
    app.dependency_overrides[get_db] = lambda: UnavailableSession()

    response = client.get("/api/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_live_runs_on_the_event_loop():
    """Rota síncrona roda no threadpool; sob carga ele lota e o ALB desiste em 5 s (#129).

    Como `async def`, a rota responde mesmo com todas as threads ocupadas.
    """
    assert inspect.iscoroutinefunction(health_controller.health_live)
