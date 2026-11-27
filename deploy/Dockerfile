# Imagem usada so no deploy (Render free).
# O plano gratis so deixa 1 container, entao aqui dentro sobem os mesmos
# servicos como processos separados, conversando por localhost.
# O codigo e as variaveis sao os mesmos do docker-compose.
FROM qdrant/qdrant:v1.12.4 AS qdrant

FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends redis-server libunwind8 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY --from=qdrant /qdrant/qdrant /opt/qdrant/qdrant
COPY --from=qdrant /qdrant/config /opt/qdrant/config

WORKDIR /app
COPY gateway/requirements.txt req-gateway.txt
COPY inferencia/requirements.txt req-inferencia.txt
COPY worker/requirements.txt req-worker.txt
RUN pip install --no-cache-dir -r req-gateway.txt -r req-inferencia.txt -r req-worker.txt

COPY comum comum
COPY gateway gateway
COPY inferencia inferencia
COPY worker worker
COPY deploy/iniciar.sh deploy/iniciar.sh
RUN python -m inferencia.modelo

ENV REDIS_URL=redis://127.0.0.1:6379/0 \
    URL_INFERENCIA=http://127.0.0.1:8001 \
    QDRANT_URL=http://127.0.0.1:6333 \
    QDRANT__TELEMETRY_DISABLED=true \
    QDRANT__STORAGE__STORAGE_PATH=/tmp/qdrant

CMD ["bash", "deploy/iniciar.sh"]
