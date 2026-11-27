import pytest

from comum import resiliencia
from comum.resiliencia import CircuitBreaker, CircuitoAberto, retentar


def quebra():
    raise RuntimeError("fora do ar")


def test_disjuntor_abre_depois_do_limite():
    cb = CircuitBreaker("teste", limite_falhas=2, espera_segundos=60)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            cb.chamar(quebra)
    assert cb.estado == "aberto"
    with pytest.raises(CircuitoAberto):
        cb.chamar(lambda: "ok")


def test_disjuntor_meio_aberto_fecha_no_sucesso():
    cb = CircuitBreaker("teste", limite_falhas=1, espera_segundos=0)
    with pytest.raises(RuntimeError):
        cb.chamar(quebra)
    assert cb.estado == "aberto"
    assert cb.chamar(lambda: "ok") == "ok"  # espera 0 -> meio -> fecha
    assert cb.estado == "fechado"


def test_retentar_com_espera_progressiva(monkeypatch):
    esperas = []
    monkeypatch.setattr(resiliencia.time, "sleep", esperas.append)
    monkeypatch.setattr(resiliencia.random, "uniform", lambda a, b: b)
    chamadas = {"n": 0}

    def instavel():
        chamadas["n"] += 1
        if chamadas["n"] < 3:
            raise RuntimeError("ainda nao")
        return "foi"

    assert retentar(instavel, tentativas=3, espera_base=0.5) == "foi"
    assert esperas == [0.5, 1.0]


def test_retentar_nao_insiste_com_circuito_aberto(monkeypatch):
    monkeypatch.setattr(resiliencia.time, "sleep", lambda s: None)
    chamadas = {"n": 0}

    def aberto():
        chamadas["n"] += 1
        raise CircuitoAberto("aberto")

    with pytest.raises(CircuitoAberto):
        retentar(aberto, tentativas=3)
    assert chamadas["n"] == 1
