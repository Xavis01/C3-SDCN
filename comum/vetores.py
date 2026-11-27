"""
Acesso ao armazenamento vetorial (Qdrant) pela API REST dele.

Usei requests direto em vez do qdrant-client pra chamada aparecer no trace
junto com as outras (o requests ja e instrumentado).
"""
import os

import requests

from comum.resiliencia import ErroServico

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
COLECAO = os.getenv("QDRANT_COLECAO", "analises")
DIMENSAO = int(os.getenv("VETOR_DIM", "256"))
TIMEOUT = float(os.getenv("QDRANT_TIMEOUT", "3"))


def _req(metodo, caminho, **kw):
    r = requests.request(metodo, f"{QDRANT_URL}{caminho}", timeout=TIMEOUT, **kw)
    if r.status_code >= 500:
        raise ErroServico(f"qdrant respondeu {r.status_code}")
    return r


def garantir_colecao():
    r = _req("GET", f"/collections/{COLECAO}")
    if r.status_code == 200:
        return False
    _req("PUT", f"/collections/{COLECAO}",
         json={"vectors": {"size": DIMENSAO, "distance": "Cosine"}}).raise_for_status()
    # indices pra filtrar por usuario e pela data (usado na limpeza da retencao)
    _req("PUT", f"/collections/{COLECAO}/index",
         json={"field_name": "usuario", "field_schema": "keyword"})
    _req("PUT", f"/collections/{COLECAO}/index",
         json={"field_name": "criado_em", "field_schema": "float"})
    return True


def salvar(ponto_id, vetor, payload):
    _req("PUT", f"/collections/{COLECAO}/points", params={"wait": "true"},
         json={"points": [{"id": ponto_id, "vector": vetor, "payload": payload}]}
         ).raise_for_status()


def buscar(vetor, usuario, k=5):
    r = _req("POST", f"/collections/{COLECAO}/points/search", json={
        "vector": vetor,
        "limit": k,
        "with_payload": True,
        "filter": {"must": [{"key": "usuario", "match": {"value": usuario}}]},
    })
    r.raise_for_status()
    return r.json()["result"]


def apagar(ponto_id):
    _req("POST", f"/collections/{COLECAO}/points/delete", params={"wait": "true"},
         json={"points": [ponto_id]}).raise_for_status()


def apagar_antigos(antes_de):
    """Remove tudo que foi criado antes do timestamp (retencao da LGPD)."""
    _req("POST", f"/collections/{COLECAO}/points/delete", params={"wait": "true"},
         json={"filter": {"must": [{"key": "criado_em", "range": {"lt": antes_de}}]}}
         ).raise_for_status()
