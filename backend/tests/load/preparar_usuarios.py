"""Cria os usuários fictícios do teste de carga e deixa cada um com N imagens prontas.

Uso (a senha vem do ambiente; os usuários são `carga01` a `cargaNN`):

    export LOAD_PASSWORD='<senha dos usuários de teste>'
    python tests/load/preparar_usuarios.py --host https://<dist>.cloudfront.net \
        --usuarios 20 --arquivos 50

Pode rodar de novo: usuário que já existe (409) é reaproveitado, e só faltam as imagens
que ainda não existem. Cada imagem é um PNG de poucos bytes gerado aqui mesmo, enviada pelo
mesmo fluxo do navegador: `POST /api/files/uploads` → POST pré-assinado no S3 → `complete`
(imagem fica `ready` na resposta, com miniatura). Assim a listagem do teste tem 50 itens
reais por usuário, como pede o RNF-01, e nenhum arquivo de mídia vai para o repositório.

Dependência: `requests` (vem junto com o `locust`).
"""

from __future__ import annotations

import argparse
import struct
import sys
import zlib

import requests
from sessao import SessaoApi, nome_usuario, senha_dos_usuarios

PALAVRAS = ["praia", "viagem", "familia", "trabalho", "festa", "paisagem", "cidade", "campo"]


def png(indice: int) -> bytes:
    """PNG 16x16 de uma cor só, diferente por índice (sem Pillow)."""

    def bloco(tipo: bytes, dados: bytes) -> bytes:
        corpo = tipo + dados
        return struct.pack(">I", len(dados)) + corpo + struct.pack(">I", zlib.crc32(corpo))

    cor = bytes([(indice * 37) % 256, (indice * 91) % 256, (indice * 53) % 256])
    linhas = b"".join(b"\x00" + cor * 16 for _ in range(16))
    cabecalho = struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + bloco(b"IHDR", cabecalho)
        + bloco(b"IDAT", zlib.compress(linhas))
        + bloco(b"IEND", b"")
    )


def cadastrar(origem: str, usuario: str, senha: str) -> str:
    sessao = SessaoApi(requests.Session(), origem)
    sessao.renovar_csrf()
    resposta = sessao.escrita(
        "POST",
        "/api/auth/register",
        json={
            "full_name": f"Usuario de carga {usuario[-2:]}",
            "username": usuario,
            "email": f"{usuario}@example.com",
            "password": senha,
        },
    )
    if resposta.status_code == 409:
        return "já existia"
    resposta.raise_for_status()
    return "criado"


def enviar_imagem(sessao: SessaoApi, indice: int) -> None:
    conteudo = png(indice)
    nome = f"{PALAVRAS[indice % len(PALAVRAS)]}_{indice:03d}.png"
    ticket = sessao.escrita(
        "POST",
        "/api/files/uploads",
        json={"filename": nome, "size_bytes": len(conteudo), "content_type": "image/png"},
    )
    ticket.raise_for_status()
    dados = ticket.json()
    formulario = dados["upload"]
    # Em dev (STORAGE_BACKEND=local) a URL é relativa: /api/files/_local-upload.
    url = formulario["url"]
    if url.startswith("/"):
        url = sessao.origem + url
    # POST pré-assinado: os campos antes do arquivo, sem cookies (vai direto ao S3).
    envio = requests.post(
        url,
        data=formulario["fields"],
        files={"file": (nome, conteudo, "image/png")},
        timeout=30,
    )
    envio.raise_for_status()
    concluido = sessao.escrita("POST", f"/api/files/{dados['file_id']}/complete")
    concluido.raise_for_status()


def preparar(origem: str, indice: int, senha: str, arquivos: int) -> None:
    usuario = nome_usuario(indice)
    situacao = cadastrar(origem, usuario, senha)
    sessao = SessaoApi(requests.Session(), origem)
    sessao.entrar(usuario, senha)
    pagina = sessao.requisicao("GET", "/api/files?page_size=1")
    pagina.raise_for_status()
    existentes = pagina.json()["total"]
    for numero in range(existentes, arquivos):
        enviar_imagem(sessao, numero)
    print(f"{usuario}: {situacao}; {max(existentes, arquivos)} arquivos ({existentes} antes)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--host", required=True, help="origem pública, ex.: https://<dist>.cloudfront.net"
    )
    parser.add_argument("--usuarios", type=int, default=20)
    parser.add_argument("--arquivos", type=int, default=50, help="imagens por usuário")
    args = parser.parse_args()
    senha = senha_dos_usuarios()
    for indice in range(1, args.usuarios + 1):
        preparar(args.host, indice, senha, args.arquivos)
    return 0


if __name__ == "__main__":
    sys.exit(main())
