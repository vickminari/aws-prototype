"""Teste de carga do SGM (issue #88, RNF-01, RNF-02 e RNF-05).

Cada usuário virtual entra com um dos usuários fictícios (`carga01`...`cargaNN`, criados
pelo `preparar_usuarios.py`) e repete o uso típico do "Meu Drive": listar 50 itens, pesquisar,
filtrar por tipo, abrir o detalhe de um arquivo e iniciar um upload. O upload iniciado é
apagado em seguida (`DELETE`), o que devolve a cota reservada: o teste pode durar o quanto
for preciso sem encher a cota nem deixar registros pendentes. Nenhuma mídia é baixada (as
URLs pré-assinadas da resposta não são seguidas), para não gerar tráfego de saída.

Uso (fora do pytest; ver tests/load/README.md):

    export LOAD_PASSWORD='<senha dos usuários de teste>'
    locust -f tests/load/locustfile.py --host https://<dist>.cloudfront.net \\
        --headless -u 20 -r 2 -t 5m --html relatorio.html --csv resultado

Variáveis: `LOAD_USERS` (quantos usuários fictícios existem, padrão 20) e `LOAD_USER_PREFIX`.
"""

from __future__ import annotations

import itertools
import os
import random

from locust import HttpUser, between, task
from sessao import SessaoApi, nome_usuario, senha_dos_usuarios

TOTAL_USUARIOS = int(os.environ.get("LOAD_USERS", "20"))
SENHA = senha_dos_usuarios()
PROXIMO = itertools.count()
BUSCAS = ["praia", "viagem", "festa", "cidade", "campo", "png"]
TIPOS = ["image", "audio", "video"]


class UsuarioDrive(HttpUser):
    """Um usuário com o "Meu Drive" aberto: pausa de 1 a 3 s entre as ações."""

    wait_time = between(1, 3)

    def on_start(self) -> None:
        self.api = SessaoApi(self.client, self.host)
        # Usuários virtuais além de LOAD_USERS reaproveitam as contas em rodízio.
        self.usuario = nome_usuario(next(PROXIMO) % TOTAL_USUARIOS + 1)
        self.api.entrar(self.usuario, SENHA)
        self.ids: list[str] = []

    @task(5)
    def listar(self) -> None:
        """RNF-01: `GET /api/files` com 50 itens."""
        resposta = self.api.requisicao("GET", "/api/files?page_size=50", "/api/files?page_size=50")
        if resposta.ok:
            self.ids = [item["id"] for item in resposta.json()["items"]]

    @task(2)
    def pesquisar(self) -> None:
        termo = random.choice(BUSCAS)
        self.api.requisicao("GET", f"/api/files?q={termo}&page_size=50", "/api/files?q=[termo]")

    @task(1)
    def filtrar(self) -> None:
        tipo = random.choice(TIPOS)
        self.api.requisicao("GET", f"/api/files?type={tipo}", "/api/files?type=[tipo]")

    @task(2)
    def detalhe(self) -> None:
        if self.ids:
            arquivo = random.choice(self.ids)
            self.api.requisicao("GET", f"/api/files/{arquivo}", "/api/files/[id]")

    @task(1)
    def iniciar_upload(self) -> None:
        """RNF-02: `POST /api/files/uploads`; o registro pendente é apagado logo depois."""
        resposta = self.api.escrita(
            "POST",
            "/api/files/uploads",
            "/api/files/uploads",
            json={"filename": "carga.png", "size_bytes": 2048, "content_type": "image/png"},
        )
        if resposta.status_code == 201:
            arquivo = resposta.json()["file_id"]
            self.api.escrita("DELETE", f"/api/files/{arquivo}", "/api/files/[id]")
