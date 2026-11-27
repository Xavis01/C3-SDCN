"""
Servico de inferencia: e onde fica a IA (modelo de sentimento do C1.A2).

Nao fica exposto pra internet, so o gateway e o worker chamam ele.
  POST /analisar          -> sentimento + vetor do texto (usado pelo worker)
  POST /buscar            -> analises parecidas no Qdrant (usado pelo gateway)
  DELETE /analises/{id}   -> apaga o vetor (pedido de exclusao do usuario)
  POST /simular-falha     -> so pra testar o circuit breaker

Rodar: uvicorn inferencia.app:app --port 8001
"""
import logging
import os
import random
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from comum import telemetria, vetores
from comum.resiliencia import CircuitBreaker, CircuitoAberto, retentar
from inferencia.embeddings import vetorizar
from inferencia.modelo import carregar_modelo

log = logging.getLogger("inferencia")
modelo = None

# falha de mentira pra testar a resiliencia de quem chama
SIMULACAO = {
    "taxa_falha": float(os.getenv("INFERENCIA_TAXA_FALHA", "0")),
    "atraso": float(os.getenv("INFERENCIA_ATRASO", "0")),
}

disjuntor_qdrant = CircuitBreaker("qdrant", limite_falhas=3, espera_segundos=15)


@asynccontextmanager
async def ciclo_vida(app):
    global modelo
    inicio = time.time()
    modelo = carregar_modelo()
    log.info("modelo carregado em %.2fs", time.time() - inicio)
    yield


app = FastAPI(title="Inferencia - C3.A2", lifespan=ciclo_vida)
tracer = telemetria.configurar("inferencia", app)


class Texto(BaseModel):
    texto: str = Field(min_length=1, max_length=2000)


class Busca(BaseModel):
    texto: str = Field(min_length=1, max_length=2000)
    usuario: str
    k: int = Field(default=5, ge=1, le=20)


class Simulacao(BaseModel):
    taxa_falha: float = Field(default=0, ge=0, le=1)
    atraso: float = Field(default=0, ge=0, le=60)


def _simular():
    if SIMULACAO["atraso"]:
        time.sleep(SIMULACAO["atraso"])
    if random.random() < SIMULACAO["taxa_falha"]:
        raise HTTPException(500, "falha simulada")


def _qdrant(funcao, *args):
    try:
        return retentar(lambda: disjuntor_qdrant.chamar(funcao, *args),
                        tentativas=3, espera_base=0.2, nome="qdrant")
    except CircuitoAberto:
        raise HTTPException(503, "armazenamento vetorial indisponivel (circuito aberto)")
    except Exception as e:
        log.error("qdrant falhou: %s", e)
        raise HTTPException(503, "armazenamento vetorial indisponivel")


@app.post("/analisar")
def analisar(entrada: Texto):
    _simular()
    inicio = time.time()
    with tracer.start_as_current_span("modelo.prever"):
        resultado = modelo.prever(entrada.texto)
    with tracer.start_as_current_span("embedding"):
        vetor = vetorizar(entrada.texto)
    ms = (time.time() - inicio) * 1000
    # nao loga o texto, so o tamanho (LGPD)
    log.info("analise ok tamanho=%d sentimento=%s tempo_ms=%.1f",
             len(entrada.texto), resultado["sentimento"], ms)
    return {
        "sentimento": resultado["sentimento"],
        "confianca": resultado["confianca"],
        "vetor": vetor,
        "modelo": "tfidf-logreg-c1a2",
        "tempo_ms": round(ms, 2),
    }


@app.post("/buscar")
def buscar(busca: Busca):
    _simular()
    vetor = vetorizar(busca.texto)
    achados = _qdrant(vetores.buscar, vetor, busca.usuario, busca.k)
    return {"resultados": [{
        "id": p["id"],
        "score": round(p["score"], 4),
        "texto": p["payload"].get("texto"),
        "sentimento": p["payload"].get("sentimento"),
        "criado_em": p["payload"].get("criado_em"),
    } for p in achados]}


@app.delete("/analises/{analise_id}")
def apagar(analise_id: str):
    _qdrant(vetores.apagar, analise_id)
    return {"apagado": analise_id}


@app.post("/simular-falha")
def simular_falha(s: Simulacao):
    SIMULACAO.update(taxa_falha=s.taxa_falha, atraso=s.atraso)
    log.warning("simulacao alterada: %s", SIMULACAO)
    return SIMULACAO


@app.get("/saude")
def saude():
    return {"status": "ok", "modelo_carregado": modelo is not None,
            "disjuntor_qdrant": disjuntor_qdrant.estado, "simulacao": SIMULACAO}
