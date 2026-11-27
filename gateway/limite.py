"""
Rate limit (TAREFA 2): janela fixa de 1 minuto guardada no Redis.

Fica no Redis e nao na memoria do gateway pra valer igual mesmo se subir
mais de uma copia do gateway.
"""
import logging
import time

import redis
from fastapi import HTTPException

log = logging.getLogger("gateway.limite")


def verificar(r, chave, limite):
    janela = int(time.time() // 60)
    k = f"limite:{chave}:{janela}"
    try:
        pipe = r.pipeline()
        pipe.incr(k)
        pipe.expire(k, 60)
        contagem = pipe.execute()[0]
    except redis.RedisError as e:
        # se o redis cair nao bloqueia todo mundo, so deixa passar e avisa
        log.error("rate limit sem redis, liberando: %s", e)
        return
    if contagem > limite:
        espera = 60 - int(time.time() % 60)
        raise HTTPException(429, f"limite de {limite} requisicoes por minuto atingido",
                            headers={"Retry-After": str(espera)})
