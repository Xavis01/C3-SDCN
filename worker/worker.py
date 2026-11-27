"""
Worker da fila: pega as analises que o gateway publicou no Redis, chama o
servico de inferencia e guarda o vetor no Qdrant.

Cada mensagem traz o contexto do trace (campo "trace"), entao o span do worker
aparece como filho do span do gateway no Jaeger, mesmo passando pela fila.

Falhou? Primeiro tenta de novo ali mesmo (retentar com espera progressiva).
Se ainda assim nao deu, devolve pra fila com tentativa+1. Na 3a vez vai pra
fila de mortas (dead-letter).

Rodar: python -m worker.worker   (pode subir varios, a fila divide a carga)
"""
import json
import logging
import os
import time

import redis
import requests
from opentelemetry import trace
from opentelemetry.propagate import extract
from opentelemetry.trace import SpanKind, Status, StatusCode

from comum import telemetria, vetores
from comum.resiliencia import CircuitBreaker, CircuitoAberto, ErroServico, retentar

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
URL_INFERENCIA = os.getenv("URL_INFERENCIA", "http://localhost:8001")
FILA = os.getenv("FILA_ANALISES", "fila:analises")
FILA_MORTA = FILA + ":mortas"
MAX_TENTATIVAS = int(os.getenv("WORKER_MAX_TENTATIVAS", "3"))
TIMEOUT = float(os.getenv("TIMEOUT_INFERENCIA", "5"))
RETENCAO_DIAS = float(os.getenv("RETENCAO_DIAS", "7"))
LIMPEZA_A_CADA = 600  # segundos

tracer = telemetria.configurar("worker")
log = logging.getLogger("worker")

disjuntor_inferencia = CircuitBreaker("inferencia", limite_falhas=3, espera_segundos=20)
disjuntor_qdrant = CircuitBreaker("qdrant", limite_falhas=3, espera_segundos=15)


def chave(analise_id):
    return f"analise:{analise_id}"


def _analisar(texto):
    r = requests.post(f"{URL_INFERENCIA}/analisar", json={"texto": texto}, timeout=TIMEOUT)
    if r.status_code >= 500:
        raise ErroServico(f"inferencia respondeu {r.status_code}")
    r.raise_for_status()
    return r.json()


def processar(r, msg):
    analise_id = msg["id"]
    if not r.exists(chave(analise_id)):
        # usuario apagou antes de processar, entao nem processa
        log.info("analise %s foi apagada, ignorando", analise_id)
        return

    r.set(chave(analise_id), json.dumps({"status": "processando", "usuario": msg["usuario"]}),
          keepttl=True)

    analise = retentar(lambda: disjuntor_inferencia.chamar(_analisar, msg["texto"]),
                       tentativas=3, espera_base=0.5, nome="inferencia")

    criado_em = time.time()
    payload = {"usuario": msg["usuario"], "texto": msg["texto"],
               "sentimento": analise["sentimento"], "criado_em": criado_em}
    with tracer.start_as_current_span("qdrant salvar vetor"):
        retentar(lambda: disjuntor_qdrant.chamar(vetores.salvar, analise_id,
                                                 analise["vetor"], payload),
                 tentativas=3, espera_base=0.3, nome="qdrant")

    r.set(chave(analise_id), json.dumps({
        "status": "pronto",
        "usuario": msg["usuario"],
        "sentimento": analise["sentimento"],
        "confianca": analise["confianca"],
        "modelo": analise["modelo"],
        "tentativas": msg.get("tentativa", 1),
        "processado_em": criado_em,
    }), keepttl=True)
    r.incr("metricas:processadas")


def falhou(r, msg, erro):
    tentativa = msg.get("tentativa", 1)
    if tentativa < MAX_TENTATIVAS:
        msg["tentativa"] = tentativa + 1
        # se o disjuntor abriu, espera ele antes de devolver pra fila
        if isinstance(erro, CircuitoAberto):
            time.sleep(min(30, disjuntor_inferencia.segundos_para_tentar()))
        r.rpush(FILA, json.dumps(msg))
        r.set(chave(msg["id"]), json.dumps({"status": "na_fila", "usuario": msg["usuario"],
                                            "tentativa": msg["tentativa"]}), keepttl=True)
        log.warning("analise %s devolvida pra fila (tentativa %d)", msg["id"], msg["tentativa"])
        return
    msg["erro"] = str(erro)
    r.rpush(FILA_MORTA, json.dumps(msg))
    r.expire(FILA_MORTA, int(RETENCAO_DIAS * 86400))
    r.set(chave(msg["id"]), json.dumps({"status": "falhou", "usuario": msg["usuario"],
                                        "erro": "nao foi possivel processar, tente de novo"}),
          keepttl=True)
    r.incr("metricas:falhas")
    log.error("analise %s foi pra fila de mortas: %s", msg["id"], erro)


def tratar(r, bruto):
    msg = json.loads(bruto)
    ctx = extract(msg.get("trace", {}))
    with tracer.start_as_current_span("fila consumir", context=ctx, kind=SpanKind.CONSUMER) as span:
        span.set_attribute("messaging.system", "redis")
        span.set_attribute("messaging.destination.name", FILA)
        span.set_attribute("messaging.message.id", msg["id"])
        span.set_attribute("analise.tentativa", msg.get("tentativa", 1))
        espera_ms = (time.time() - msg.get("enviado_em", time.time())) * 1000
        span.set_attribute("fila.espera_ms", round(espera_ms, 1))
        inicio = time.time()
        try:
            processar(r, msg)
            log.info("analise %s ok tamanho=%d espera_fila_ms=%.0f tempo_ms=%.0f",
                     msg["id"], len(msg["texto"]), espera_ms, (time.time() - inicio) * 1000)
        except Exception as e:
            span.record_exception(e)
            span.set_status(Status(StatusCode.ERROR, str(e)))
            falhou(r, msg, e)


def limpar_antigos():
    limite = time.time() - RETENCAO_DIAS * 86400
    try:
        with tracer.start_as_current_span("retencao limpar antigos"):
            vetores.apagar_antigos(limite)
        log.info("limpeza de retencao feita (mais de %.0f dias)", RETENCAO_DIAS)
    except Exception as e:
        log.warning("limpeza de retencao falhou: %s", e)


def esperar_qdrant():
    while True:
        try:
            if vetores.garantir_colecao():
                log.info("colecao '%s' criada no qdrant", vetores.COLECAO)
            return
        except Exception as e:
            log.warning("qdrant ainda nao respondeu (%s), tentando em 3s", e)
            time.sleep(3)


def main():
    r = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    esperar_qdrant()
    log.info("worker pronto, ouvindo '%s'", FILA)
    ultima_limpeza = 0
    while True:
        if time.time() - ultima_limpeza > LIMPEZA_A_CADA:
            limpar_antigos()
            ultima_limpeza = time.time()
        try:
            item = r.blpop([FILA], timeout=5)
        except redis.RedisError as e:
            log.error("sem conexao com o redis (%s), tentando em 3s", e)
            time.sleep(3)
            continue
        if item:
            try:
                tratar(r, item[1])
            except redis.RedisError as e:
                # caiu o redis no meio, essa mensagem se perde (ver trade-offs no README)
                log.error("erro no redis tratando mensagem: %s", e)


if __name__ == "__main__":
    main()
