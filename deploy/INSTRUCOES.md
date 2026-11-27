# Deploy no Render (free)

Usei o Render porque da HTTPS automatico e nao pede cartao.

1. Criar conta em render.com entrando com o GitHub.
2. New > Blueprint > escolher o repo `C3-SDCN`. Ele le o `render.yaml`.
3. Ele pede o valor de `USUARIOS` (formato `nome:senha:papel,...`). O `JWT_SEGREDO` e gerado sozinho.
4. Apply. O build usa `deploy/Dockerfile` e demora uns 5 min na primeira vez.
5. A URL fica `https://plataforma-ia-c3a2.onrender.com`. Testar `/saude` e `/docs`.

Cada push na main faz deploy de novo sozinho.

## Por que uma imagem separada pro deploy

O plano gratis so tem 1 web service com 512 MB, sem background worker e sem servico privado.
Entao `deploy/Dockerfile` coloca Redis, Qdrant, inferencia, worker e gateway no mesmo container,
cada um como um processo (`deploy/iniciar.sh`). O codigo e o mesmo do docker-compose.

Testar local igual vai rodar la:

```bash
docker build -f deploy/Dockerfile -t plataforma-nuvem .
docker run --rm -p 9000:10000 -e PORT=10000 -m 512m plataforma-nuvem
curl localhost:9000/saude
```
