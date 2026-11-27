#!/usr/bin/env bash
# sobe redis, qdrant, inferencia e worker em segundo plano e o gateway na porta publica.
# se qualquer um morrer o container sai e o Render reinicia.
set -u

redis-server --save "" --appendonly no --bind 127.0.0.1 &
(cd /opt/qdrant && ./qdrant) &
uvicorn inferencia.app:app --host 127.0.0.1 --port 8001 &
# espera a inferencia carregar o modelo antes de abrir o resto
for i in $(seq 1 60); do
  python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/saude')" 2>/dev/null && break
  sleep 1
done
python -u -m worker.worker &
uvicorn gateway.app:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips="*" &

wait -n
echo "um dos processos parou, saindo"
exit 1
