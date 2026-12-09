"""Sessão por cookie com CSRF, compartilhada pelo locustfile e pelo preparar_usuarios.

O fluxo é o mesmo do frontend (ARQ §5.6): `GET /api/auth/csrf` cria a pré-sessão e devolve
o token; o login é um formulário com `X-CSRF-Token` e `Origin`; depois do login, um novo
`GET /api/auth/csrf` devolve o token ligado à sessão, usado nas escritas seguintes.

A API confere o `Origin` contra `CSRF_TRUSTED_ORIGINS`, então ele precisa ser exatamente a
origem pública (`https://<dist>.cloudfront.net` em produção, `http://localhost:5173` em dev).
Funciona com `requests.Session` e com o `HttpSession` do Locust, que herda dela.
"""

from __future__ import annotations

import os
from typing import Any

PREFIXO_USUARIO = os.environ.get("LOAD_USER_PREFIX", "carga")


def nome_usuario(indice: int) -> str:
    """`carga01`, `carga02`, ... (o prefixo vem de `LOAD_USER_PREFIX`)."""
    return f"{PREFIXO_USUARIO}{indice:02d}"


def senha_dos_usuarios() -> str:
    """Senha dos usuários fictícios, sempre por variável de ambiente (nunca no código)."""
    senha = os.environ.get("LOAD_PASSWORD", "")
    if len(senha) < 8:
        raise SystemExit("Defina LOAD_PASSWORD (mínimo 8 caracteres, com letra e número).")
    return senha


class SessaoApi:
    """Envolve uma sessão HTTP com a origem pública e o token CSRF atual."""

    def __init__(self, http: Any, origem: str) -> None:
        self.http = http
        self.origem = origem.rstrip("/")
        self.csrf = ""
        # O HttpSession do Locust usa o --host e agrupa as estatísticas pelo `name`;
        # o requests puro precisa da URL completa e não aceita `name`.
        self._locust = getattr(http, "base_url", None) is not None

    def requisicao(self, metodo: str, caminho: str, nome: str | None = None, **kwargs: Any):
        url = caminho if self._locust else self.origem + caminho
        if self._locust and nome:
            kwargs["name"] = nome
        return self.http.request(metodo, url, **kwargs)

    def escrita(self, metodo: str, caminho: str, nome: str | None = None, **kwargs: Any):
        """Requisição que altera estado: leva `X-CSRF-Token` e `Origin`."""
        cabecalhos = {"X-CSRF-Token": self.csrf, "Origin": self.origem}
        cabecalhos.update(kwargs.pop("headers", {}))
        return self.requisicao(metodo, caminho, nome, headers=cabecalhos, **kwargs)

    def renovar_csrf(self) -> None:
        resposta = self.requisicao("GET", "/api/auth/csrf", "/api/auth/csrf")
        resposta.raise_for_status()
        self.csrf = resposta.json()["csrf_token"]

    def entrar(self, usuario: str, senha: str) -> None:
        """Pré-sessão → login por formulário → token CSRF da sessão autenticada."""
        self.renovar_csrf()
        resposta = self.escrita(
            "POST",
            "/api/auth/login",
            "/api/auth/login",
            data={"username": usuario, "password": senha},
        )
        resposta.raise_for_status()
        self.renovar_csrf()
