import json

import fakeredis
import pytest
from fastapi.testclient import TestClient

from gateway import app as gw


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(gw, "r", fakeredis.FakeRedis(decode_responses=True))
    return TestClient(gw.app)


def token(cliente, usuario="demo", senha="demo123"):
    resp = cliente.post("/login", json={"usuario": usuario, "senha": senha})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_sem_token_da_401(cliente):
    assert cliente.post("/analises", json={"texto": "oi"}).status_code == 401


def test_token_invalido_da_401(cliente):
    resp = cliente.post("/analises", json={"texto": "oi"},
                        headers={"Authorization": "Bearer abc.def.ghi"})
    assert resp.status_code == 401


def test_senha_errada(cliente):
    assert cliente.post("/login", json={"usuario": "demo", "senha": "x"}).status_code == 401


def test_publica_na_fila_com_trace(cliente):
    resp = cliente.post("/analises", json={"texto": "gostei muito"}, headers=token(cliente))
    assert resp.status_code == 202
    msg = json.loads(gw.r.lpop(gw.FILA))
    assert msg["id"] == resp.json()["id"]
    assert msg["usuario"] == "demo"
    assert "trace" in msg


def test_outro_usuario_nao_ve(cliente):
    analise = cliente.post("/analises", json={"texto": "oi"}, headers=token(cliente)).json()
    resp = cliente.get(f"/analises/{analise['id']}", headers=token(cliente, "admin", "admin123"))
    assert resp.status_code == 404


def test_rate_limit(cliente, monkeypatch):
    monkeypatch.setattr(gw, "LIMITE_POR_MINUTO", 3)
    h = token(cliente)
    codigos = [cliente.post("/analises", json={"texto": "oi"}, headers=h).status_code
               for _ in range(4)]
    assert codigos == [202, 202, 202, 429]
