"""`get_db` reserva uma vaga do `SessionLimiter` antes de abrir a sessão (issue #129).

Sem a vaga, uma requisição a mais ficaria presa numa thread esperando conexão do pool; com
todas as threads assim, quem tem a conexão não consegue thread para devolvê-la (deadlock).
"""

import anyio
import pytest

from app import dependencies
from app.core.database import SessionLimiter
from app.core.exceptions import DatabaseUnavailableError


class FakeSession:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


@pytest.fixture
def sessions(monkeypatch) -> list[FakeSession]:
    created: list[FakeSession] = []

    def factory() -> FakeSession:
        created.append(FakeSession())
        return created[-1]

    monkeypatch.setattr(dependencies, "SessionLocal", factory)
    monkeypatch.setattr(dependencies, "session_limiter", SessionLimiter(limit=1, timeout=0.05))
    return created


def test_get_db_opens_a_session_and_closes_it_at_the_end(sessions):
    async def scenario():
        request = dependencies.get_db()
        db = await request.__anext__()
        assert db is sessions[0]
        await request.aclose()

    anyio.run(scenario)

    assert sessions[0].closed


def test_get_db_without_a_free_slot_raises_database_unavailable(sessions):
    async def scenario():
        first = dependencies.get_db()
        await first.__anext__()
        with pytest.raises(DatabaseUnavailableError):
            await dependencies.get_db().__anext__()
        await first.aclose()

    anyio.run(scenario)

    # A segunda requisição não chegou a abrir sessão
    assert len(sessions) == 1


def test_get_db_frees_the_slot_when_the_request_ends(sessions):
    async def scenario():
        first = dependencies.get_db()
        await first.__anext__()
        await first.aclose()
        second = dependencies.get_db()
        await second.__anext__()
        await second.aclose()

    anyio.run(scenario)

    assert [session.closed for session in sessions] == [True, True]
