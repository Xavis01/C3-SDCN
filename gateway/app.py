"""
API Gateway - porta de entrada unica da plataforma (o unico servico publico).

- /login emite o JWT, as outras rotas exigem o token (TAREFA 1)
- rate limit por usuario e, no login, por IP (TAREFA 2)
- POST /analises publica na fila do Redis e responde 202 na hora
- busca e exclusao vao pro servico de inferencia por REST, passando por
  tempo-limite + retentativa + circuit breaker

Rodar: uvicorn gateway.app:app --port 8000
"""
import hashlib
import json
import logging
import os
import time
import uuid

import redis
import requests
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.propagate import inject
from opentelemetry.trace import SpanKind
from pydantic import BaseModel, Field

from comum import telemetria
from comum.resiliencia import CircuitBreaker, CircuitoAberto, ErroServico, retentar
from gateway import auth, limite

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
URL_INFERENCIA = os.getenv("URL_INFERENCIA", "http://localhost:8001")
FILA = os.getenv("FILA_ANALISES", "fila:analises")
TIMEOUT = float(os.getenv("TIMEOUT_INFERENCIA", "5"))
LIMITE_POR_MINUTO = int(os.getenv("LIMITE_POR_MINUTO", "30"))
LIMITE_LOGIN_POR_MINUTO = int(os.getenv("LIMITE_LOGIN_POR_MINUTO", "10"))
RESULTADO_TTL = int(float(os.getenv("RESULTADO_TTL_HORAS", "24")) * 3600)

app = FastAPI(title="Plataforma de IA - C3.A2",
              description="Analise de sentimento como servico. Faca login em /login e "
                          "use o token no botao Authorize.")
tracer = telemetria.configurar("gateway", app)
log = logging.getLogger("gateway")

r = redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=3)
disjuntor = CircuitBreaker("inferencia", limite_falhas=int(os.getenv("CB_LIMITE_FALHAS", "3")),
                           espera_segundos=int(os.getenv("CB_ESPERA_SEGUNDOS", "20")))

if auth.SEGREDO == "troque-este-segredo":
    log.warning("JWT_SEGREDO com valor padrao, troque antes de publicar")


class Login(BaseModel):
    usuario: str
    senha: str


class NovaAnalise(BaseModel):
    texto: str = Field(min_length=1, max_length=2000, examples=["o atendimento foi otimo"])


class Busca(BaseModel):
    texto: str = Field(min_length=1, max_length=2000, examples=["entrega atrasada"])
    k: int = Field(default=5, ge=1, le=20)


class Simulacao(BaseModel):
    taxa_falha: float = Field(default=0, ge=0, le=1)
    atraso: float = Field(default=0, ge=0, le=60)


@app.middleware("http")
async def registrar(request: Request, call_next):
    inicio = time.time()
    resposta = await call_next(request)
    ms = (time.time() - inicio) * 1000
    tid = telemetria.trace_id_atual()
    if tid:
        resposta.headers["X-Trace-Id"] = tid
    # so metodo, rota e status, nada do corpo nem do usuario
    log.info("%s %s -> %d (%.1fms)", request.method, request.url.path, resposta.status_code, ms)
    return resposta


@app.exception_handler(redis.RedisError)
async def redis_fora(request, exc):
    log.error("redis indisponivel: %s", exc)
    return JSONResponse(status_code=503, content={"detail": "fila indisponivel, tente de novo"})


def ip_do_cliente(request):
    # atras do proxy da nuvem o IP real vem no X-Forwarded-For
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return ip or (request.client.host if request.client else "desconhecido")


def com_limite(usuario=Depends(auth.usuario_atual)):
    limite.verificar(r, f"u:{usuario['sub']}", LIMITE_POR_MINUTO)
    return usuario


def chamar_inferencia(metodo, caminho, **kw):
    def uma_vez():
        resp = requests.request(metodo, f"{URL_INFERENCIA}{caminho}", timeout=TIMEOUT, **kw)
        if resp.status_code >= 500:
            raise ErroServico(f"inferencia respondeu {resp.status_code}")
        return resp

    try:
        return retentar(lambda: disjuntor.chamar(uma_vez), tentativas=3,
                        espera_base=0.5, nome="inferencia")
    except CircuitoAberto:
        raise HTTPException(503, "servico de inferencia indisponivel (circuito aberto)",
                            headers={"Retry-After": str(disjuntor.segundos_para_tentar())})
    except (requests.RequestException, ErroServico) as e:
        log.error("inferencia falhou depois das tentativas: %s", e)
        raise HTTPException(503, "servico de inferencia indisponivel")


@app.get("/")
def inicio():
    return {"servico": "plataforma-ia C3.A2", "docs": "/docs", "saude": "/saude"}


@app.get("/saude")
def saude():
    try:
        redis_ok = bool(r.ping())
    except redis.RedisError:
        redis_ok = False
    return {"status": "ok" if redis_ok else "degradado", "redis": redis_ok,
            "disjuntor_inferencia": disjuntor.estado}


@app.post("/login")
def login(dados: Login, request: Request):
    # IP vira hash pra nao guardar o IP em si nem no Redis
    ip_hash = hashlib.sha256(ip_do_cliente(request).encode()).hexdigest()[:16]
    limite.verificar(r, f"login:{ip_hash}", LIMITE_LOGIN_POR_MINUTO)
    papel = auth.autenticar(dados.usuario, dados.senha)
    if papel is None:
        raise HTTPException(401, "usuario ou senha invalidos")
    return {"access_token": auth.emitir_token(dados.usuario, papel), "token_type": "bearer",
            "expira_em_min": auth.EXPIRA_MIN}


@app.post("/analises", status_code=202)
def nova_analise(entrada: NovaAnalise, usuario=Depends(com_limite)):
    analise_id = str(uuid.uuid4())
    with tracer.start_as_current_span("fila publicar", kind=SpanKind.PRODUCER) as span:
        span.set_attribute("messaging.system", "redis")
        span.set_attribute("messaging.destination.name", FILA)
        span.set_attribute("messaging.message.id", analise_id)
        msg = {"id": analise_id, "usuario": usuario["sub"], "texto": entrada.texto,
               "tentativa": 1, "enviado_em": time.time(), "trace": {}}
        inject(msg["trace"])  # coloca o traceparent dentro da mensagem
        pipe = r.pipeline()
        pipe.set(f"analise:{analise_id}", json.dumps({"status": "na_fila", "usuario": usuario["sub"]}),
                 ex=RESULTADO_TTL)
        pipe.rpush(FILA, json.dumps(msg))
        pipe.execute()
    return {"id": analise_id, "status": "na_fila", "consultar": f"/analises/{analise_id}"}


def _analise_do_usuario(analise_id, usuario):
    bruto = r.get(f"analise:{analise_id}")
    if not bruto:
        raise HTTPException(404, "analise nao encontrada (ou ja expirou)")
    dados = json.loads(bruto)
    if dados.get("usuario") != usuario["sub"]:
        raise HTTPException(404, "analise nao encontrada (ou ja expirou)")
    return dados


@app.get("/analises/{analise_id}")
def ver_analise(analise_id: str, usuario=Depends(com_limite)):
    dados = _analise_do_usuario(analise_id, usuario)
    dados.pop("usuario", None)
    return {"id": analise_id, **dados}


@app.delete("/analises/{analise_id}")
def apagar_analise(analise_id: str, usuario=Depends(com_limite)):
    """Direito de exclusao (LGPD): apaga o resultado e o vetor com o texto."""
    _analise_do_usuario(analise_id, usuario)
    chamar_inferencia("DELETE", f"/analises/{analise_id}")
    r.delete(f"analise:{analise_id}")
    return {"apagado": analise_id}


@app.post("/busca")
def busca(entrada: Busca, usuario=Depends(com_limite)):
    """Acha as analises parecidas do proprio usuario no armazenamento vetorial."""
    resp = chamar_inferencia("POST", "/buscar", json={"texto": entrada.texto,
                                                      "usuario": usuario["sub"], "k": entrada.k})
    if resp.status_code != 200:
        raise HTTPException(resp.status_code, resp.json().get("detail", "erro na busca"))
    return resp.json()


@app.get("/metricas")
def metricas(usuario=Depends(com_limite)):
    pipe = r.pipeline()
    pipe.llen(FILA)
    pipe.llen(FILA + ":mortas")
    pipe.get("metricas:processadas")
    pipe.get("metricas:falhas")
    fila, mortas, processadas, falhas = pipe.execute()
    return {"fila_pendentes": fila, "fila_mortas": mortas,
            "processadas": int(processadas or 0), "falhas": int(falhas or 0),
            "disjuntor_inferencia": disjuntor.estado, "falhas_seguidas": disjuntor.falhas}


@app.post("/admin/simular-falha")
def simular_falha(s: Simulacao, usuario=Depends(auth.somente_admin)):
    """So pra demonstrar a resiliencia: faz a inferencia falhar ou demorar."""
    resp = requests.post(f"{URL_INFERENCIA}/simular-falha", json=s.model_dump(), timeout=TIMEOUT)
    return Response(content=resp.content, status_code=resp.status_code,
                    media_type="application/json")
