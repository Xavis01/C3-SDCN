# C3.A2 - Plataforma de IA como Servico

Sistemas Distribuidos e Computacao em Nuvem - FAESA 2026/2

Lucas Xavier

Analise de sentimento como servico: o cliente faz login, manda um texto, o texto passa por
uma fila, um worker chama o servico de inferencia (o modelo do C1.A2) e guarda o vetor do
texto num banco vetorial (Qdrant). Depois da pra consultar o resultado e buscar analises
parecidas. Feito em cima do kit `sd-2026-2-kit-c3a2`, juntando o que eu fiz no C1.A2 (modelo,
fila, worker) e no C2.A2 (circuit breaker, busca por similaridade).

**URL publica:** https://plataforma-ia-c3a2.onrender.com (docs em `/docs`)

> O plano gratis do Render dorme depois de 15 min sem acesso. A primeira requisicao pode
> demorar uns 50s pra acordar, depois fica normal.

## Arquitetura

```mermaid
flowchart LR
    C([cliente]) -- "HTTPS + JWT" --> G[gateway :8000<br/>login, rate limit]
    G -- "RPUSH fila:analises<br/>(com traceparent)" --> R[(Redis<br/>fila + resultados)]
    R -- BLPOP --> W[worker]
    W -- "REST POST /analisar<br/>timeout + retry + CB" --> I[inferencia :8001<br/>modelo de sentimento]
    W -- "grava vetor" --> Q[(Qdrant<br/>armazenamento vetorial)]
    W -- "guarda resultado" --> R
    G -- "REST /buscar, DELETE<br/>timeout + retry + CB" --> I
    I -- "busca por similaridade" --> Q
    G & W & I -. "OTLP" .-> J[Jaeger :16686]
```

Versao texto:

```
cliente -> gateway -> [fila Redis] -> worker -> inferencia (sentimento + vetor)
                                         worker -> qdrant (salva vetor)
cliente -> gateway -> inferencia /buscar -> qdrant
todos -> jaeger (traces)
```

### Servicos

| Pasta | Servico | O que faz |
|---|---|---|
| `gateway/` | API Gateway | Unico servico exposto. Login com JWT, rate limit por usuario, publica as analises na fila e repassa busca/exclusao pra inferencia. |
| `inferencia/` | Servico de inferencia | Carrega o modelo de sentimento do C1.A2 uma vez so e gera o embedding do texto. Tambem faz a busca no Qdrant. Nao tem porta aberta pra fora. |
| `worker/` | Worker de fila | Consome a fila, chama a inferencia, grava o vetor no Qdrant e o resultado no Redis. Da pra subir varios. |
| Qdrant | Armazenamento vetorial | Guarda o vetor de cada texto (256 dimensoes, cosseno) com o sentimento e o dono. |
| Redis | Fila e estado | Fila `fila:analises`, fila de mortas, status das analises e contadores do rate limit. |
| Jaeger | Rastreamento | Recebe os spans de todos os servicos (OpenTelemetry). |
| `comum/` | Codigo compartilhado | Circuit breaker, retentativa, telemetria e cliente do Qdrant. |

Cada servico nosso tem o proprio Dockerfile (`gateway/Dockerfile`, `inferencia/Dockerfile`,
`worker/Dockerfile`). Eles nao importam codigo um do outro, so o `comum/`.

### Comunicacao

- **REST** sincrono: cliente -> gateway, gateway -> inferencia (`/buscar`, `DELETE /analises`),
  worker -> inferencia (`/analisar`), inferencia/worker -> Qdrant (API REST dele).
- **Mensageria**: o `POST /analises` nao espera a IA. O gateway faz `RPUSH` da mensagem na
  fila e ja responde 202 com o id. O worker pega com `BLPOP`. Se o worker estiver fora do ar
  a mensagem espera na fila. O cliente consulta `GET /analises/{id}` ate ficar `pronto`.
- Os servicos se acham pelo nome no docker (`redis`, `qdrant`, `inferencia`), nada de IP fixo.
  Toda configuracao vem de variavel de ambiente.

### Fluxo de uma analise

1. `POST /login` com usuario e senha -> recebe o token.
2. `POST /analises` com o token -> gateway valida o JWT, checa o rate limit, cria o status
   `na_fila` no Redis e publica a mensagem (com o contexto do trace dentro).
3. Worker consome, marca `processando`, chama `POST /analisar` na inferencia.
4. Inferencia roda o modelo e devolve sentimento, confianca e vetor.
5. Worker grava o vetor no Qdrant e o resultado no Redis (`pronto`).
6. `GET /analises/{id}` devolve o resultado. `POST /busca` acha as analises parecidas do
   proprio usuario.

## Como executar

Precisa do Docker (Docker Desktop no Windows).

```bash
git clone https://github.com/Xavis01/C3-SDCN.git
cd C3-SDCN
cp .env.example .env          # opcional, sem ele usa os valores padrao
docker compose up --build
```

Sobe 6 containers: `redis`, `qdrant`, `jaeger`, `inferencia`, `worker` e `gateway`.
Quando aparecer `Uvicorn running on http://0.0.0.0:8000` no gateway ta pronto.

- API: http://localhost:8000/docs
- Jaeger: http://localhost:16686

Mais workers: `docker compose up --build --scale worker=3`.

### Testando (troque a URL pela publica se quiser)

```bash
URL=http://localhost:8000

# login (usuarios padrao: demo/demo123 e admin/admin123, ver USUARIOS no .env)
curl -X POST $URL/login -H "Content-Type: application/json" \
  -d '{"usuario":"demo","senha":"demo123"}'
TOKEN=<cola o access_token aqui>

# manda pra fila -> 202 com o id
curl -X POST $URL/analises -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"texto":"a entrega atrasou e veio quebrado"}'

# resultado
curl $URL/analises/<id> -H "Authorization: Bearer $TOKEN"

# analises parecidas (so as suas)
curl -X POST $URL/busca -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"texto":"produto atrasado","k":3}'

# fila, mortas, processadas, estado do disjuntor
curl $URL/metricas -H "Authorization: Bearer $TOKEN"

# apagar (LGPD)
curl -X DELETE $URL/analises/<id> -H "Authorization: Bearer $TOKEN"
```

Pelo `/docs` tambem da: faz o `/login`, copia o token e clica em **Authorize**.

### Testes automatizados

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Testam o circuit breaker, a retentativa com espera progressiva, JWT (sem token, token
invalido, senha errada), publicacao na fila com o trace e o rate limit. Rodam no GitHub
Actions a cada push (`.github/workflows/ci.yml`), junto com o build de todas as imagens.

## Endpoints do gateway

| Rota | Auth | O que faz |
|---|---|---|
| `POST /login` | - | usuario e senha -> JWT (limite de 10 tentativas/min por IP) |
| `POST /analises` | JWT | publica na fila, 202 com o id |
| `GET /analises/{id}` | JWT | status/resultado (so o dono ve) |
| `DELETE /analises/{id}` | JWT | apaga resultado e vetor |
| `POST /busca` | JWT | analises parecidas do usuario no Qdrant |
| `GET /metricas` | JWT | tamanho da fila, mortas, processadas, disjuntor |
| `POST /admin/simular-falha` | JWT admin | faz a inferencia falhar/demorar pra testar |
| `GET /saude` | - | status do gateway e do Redis |

## Resiliencia

Codigo em `comum/resiliencia.py`, usado no gateway, no worker e na inferencia.

- **Tempo-limite**: toda chamada HTTP tem `timeout` (`TIMEOUT_INFERENCIA`, padrao 5s; Qdrant 3s).
- **Retentativa com espera progressiva**: ate 3 tentativas, esperando 0.5s, 1s, 2s... com
  jitter (um valor aleatorio entre metade e o total) pra varios workers nao baterem juntos.
  So erro de rede e 5xx sao retentados, 4xx nao.
- **Circuit breaker**: um disjuntor por dependencia (gateway->inferencia, worker->inferencia,
  worker->qdrant, inferencia->qdrant). Abre depois de 3 falhas seguidas, recusa na hora por
  20s, depois deixa uma chamada de teste passar (meio aberto).
- **Na fila**: se mesmo com as retentativas nao der, o worker devolve a mensagem pra fila com
  `tentativa+1` (se o disjuntor ta aberto ele espera reabrir antes). Na 3a vez vai pra
  `fila:analises:mortas` e o status vira `falhou`.

Testes que fiz (com o usuario admin):

```bash
curl -X POST $URL/admin/simular-falha -H "Authorization: Bearer $TOKEN_ADMIN" \
  -H "Content-Type: application/json" -d '{"taxa_falha":1}'
```

- `/busca` 3 vezes seguidas: a 1a tenta 3x e da 503 em ~1.1s, as outras dao 503
  "circuito aberto" em ~15ms (nem tentam).
- `POST /analises` com a falha ligada: o worker tenta 3x, o disjuntor abre, a mensagem volta
  pra fila, e no fim vai pra fila de mortas. `/metricas` mostra `fila_mortas: 1`.
- `{"atraso": 8}`: estoura o timeout de 5s e conta como falha no disjuntor.
- `docker compose stop worker` e manda analises: ficam na fila (`fila_pendentes` sobe). Deu
  `start` de novo, foram processadas.
- Subindo o container de deploy, o worker comecou antes da inferencia carregar o modelo: as
  primeiras tentativas falharam, o disjuntor abriu, e depois a mensagem foi processada sozinha.

Volta ao normal com `{"taxa_falha":0, "atraso":0}`.

## Observabilidade

OpenTelemetry em todos os servicos (`comum/telemetria.py`), exportando por OTLP pro Jaeger.

- FastAPI e `requests` instrumentados automaticamente, entao o `traceparent` passa sozinho
  nas chamadas REST.
- Na fila nao tem cabecalho HTTP, entao o gateway injeta o contexto do trace dentro da
  mensagem (`msg["trace"]`) e o worker extrai antes de abrir o span `fila consumir`. Assim
  um trace so mostra o caminho todo:

```
gateway     POST /analises          8 ms
gateway       fila publicar         1 ms
worker        fila consumir        55 ms   (fila.espera_ms no atributo)
worker          POST /analisar     28 ms
inferencia        modelo.prever     9 ms
inferencia        embedding         1 ms
worker          qdrant salvar vetor 19 ms
```

(medido aqui no meu PC com o docker compose)

- O gateway devolve o header `X-Trace-Id` em toda resposta, e todos os logs tem
  `trace=<id>`. Da pra pegar o id da resposta e procurar no Jaeger.
- `GET /metricas` serve de painel simples (fila, mortas, processadas, falhas, disjuntor).
- No deploy nao tem Jaeger (nao cabe no plano gratis), mas o trace_id continua nos logs e
  no header. Se quiser mandar pra fora e so setar `OTEL_EXPORTER_OTLP_ENDPOINT`
  (ex.: Grafana Cloud).

## Deploy

No Render, plano free, usando o `render.yaml` (Blueprint) e a imagem `deploy/Dockerfile`.
O passo a passo ta em `deploy/INSTRUCOES.md`.

O plano gratis so permite **um** container web e nao tem worker em segundo plano, entao a
imagem de deploy roda os mesmos servicos como processos separados dentro do container
(`deploy/iniciar.sh`): Redis, Qdrant, inferencia, worker e gateway. O codigo e as variaveis
sao os mesmos do compose, so os enderecos viram `127.0.0.1`. Testei ela localmente limitada
a 512 MB (`docker run -m 512m`) e ficou em ~270 MB.

O HTTPS e do proprio Render (certificado automatico, HTTP redireciona pra HTTPS). O gateway
sobe com `--proxy-headers` pra ler o IP real do `X-Forwarded-For`.

## Seguranca

- **JWT** (HS256) no gateway. `/login` emite o token com `sub`, `papel`, `exp` (60 min) e
  `jti`. Sem token, token invalido ou expirado -> 401. Rota de admin com usuario comum -> 403.
- O segredo vem de `JWT_SEGREDO`. No Render ele e gerado aleatorio (`generateValue`). O
  gateway avisa no log se estiver com o valor padrao.
- Senha comparada com `hmac.compare_digest` (tempo constante).
- **Rate limit**: 30 req/min por usuario e 10 logins/min por IP, guardado no Redis (vale
  mesmo com varias copias do gateway). Passou do limite -> 429 com `Retry-After`.
- **HTTPS** na URL publica.
- So o gateway tem porta aberta. Inferencia, worker, Redis e Qdrant ficam na rede interna.
- Containers rodam com usuario sem root. `.env` fora do git.
- Cada usuario so ve e busca as proprias analises (filtro por dono no Redis e no Qdrant).

## Conformidade (LGPD)

**Quais dados sao tratados**

| Dado | Onde fica | Por quanto tempo |
|---|---|---|
| Texto enviado pra analise (pode ter dado pessoal se o usuario escrever) | Fila Redis ate ser processado, depois no Qdrant junto com o vetor | ate **7 dias** (`RETENCAO_DIAS`), o worker apaga os antigos a cada 10 min |
| Resultado da analise (sentimento, confianca) e o dono | Redis | **24 horas** (`RESULTADO_TTL_HORAS`, TTL da chave) |
| Nome de usuario | dentro do token e junto da analise | enquanto a analise existir |
| IP do cliente | so o hash SHA-256 (truncado) no contador do rate limit de login | **60 segundos** |
| Mensagens que falharam | fila de mortas no Redis | ate 7 dias (expira a lista) |

**Finalidade**: o texto so e usado pra fazer a analise de sentimento pedida pelo usuario e
pra busca de analises parecidas dele mesmo. Nao vai pra terceiros (o modelo roda local, sem
API externa) e nao e usado pra treinar nada.

**O que nao vai pra log nem pro trace**: o texto. Os logs tem so id, tamanho do texto,
tempos e status. A instrumentacao do Redis ficou de fora de proposito porque ela grava os
argumentos dos comandos (que teriam o texto). Os spans tem rota, id e tempos.

**Direitos do titular**: `DELETE /analises/{id}` apaga na hora o resultado e o vetor com o
texto. Fora isso tudo expira sozinho nos prazos acima. No deploy gratis o disco nao e
persistente, entao reiniciar o servico tambem apaga tudo.

**Base legal**: o proprio usuario manda o texto pra receber a analise (execucao do servico
pedido por ele). Como e um trabalho academico, os usuarios sao fixos de teste e a recomendacao
e nao mandar dado pessoal real.

## Relatorio de trade-offs

### CAP

O sistema e pequeno (um Redis e um Qdrant, sem replica), entao particao aqui e mais "um
servico nao alcanca o outro". As escolhas foram por pedaco:

- **Escrita de analise: prefere consistencia (CP)**. Se o gateway nao alcanca o Redis ele
  devolve 503 em vez de aceitar e guardar em memoria. Melhor recusar do que dar um id que
  nunca vai ter resultado.
- **Resultado e busca: consistencia eventual**. O 202 volta antes da IA rodar, entao logo
  depois o `GET` mostra `na_fila`/`processando`, e a `/busca` ainda nao acha a analise nova.
  Em troca o gateway responde em milissegundos e aguenta pico (a fila absorve).
- **Rate limit: prefere disponibilidade (AP)**. Se o Redis cair o limite libera em vez de
  bloquear todo mundo. Pior caso alguem passa do limite por um tempo.
- **Circuit breaker** e a mesma ideia: quando a inferencia cai o gateway responde 503 rapido
  em vez de deixar o cliente pendurado.
- A fila com `BLPOP` e **no maximo uma vez**: se o worker morrer depois de tirar a mensagem
  e antes de terminar, aquela analise se perde (fica `processando` ate expirar). Daria pra
  resolver com `BLMOVE` pra uma lista de "em processamento" ou Redis Streams com ACK, mas
  aumenta bastante a complexidade. Retentativa e dead-letter cobrem o caso mais comum, que e
  a inferencia falhar.

### Custo

- Hoje: **R$ 0**. Render free (512 MB, 0.1 CPU), sem cartao. O modelo roda local, entao nao
  tem custo de API de IA por requisicao.
- O preco disso: o servico dorme depois de 15 min (cold start de ~50s), nao tem disco
  persistente e tudo roda num container so. Ou seja, nao escala horizontal e se o container
  cair, cai tudo junto.
- Pra separar de verdade na nuvem (cada servico num container, Redis e Qdrant gerenciados,
  workers escalando pela fila) ja sai do gratis: no Render seriam uns US$ 7/mes por
  servico mais Redis pago, algo em torno de US$ 30 a 40/mes. O docker-compose ja ta
  dividido assim, entao a mudanca seria so de infraestrutura.
- Trocar o modelo local por um LLM pago por API melhoraria a qualidade mas teria custo por
  chamada, e ai o rate limit passa a proteger dinheiro tambem.

### Latencia

Medido no docker compose local:

| Etapa | Tempo |
|---|---|
| `POST /analises` (cliente recebe o 202) | ~8 ms |
| publicar na fila | ~1 ms |
| worker inteiro (inferencia + Qdrant + Redis) | ~55 ms |
| inferencia (modelo + embedding) | ~20 ms |
| gravar no Qdrant | ~17 ms |
| `/busca` com o disjuntor aberto | ~15 ms (falha rapida) |

- A fila deixa o tempo que o cliente espera baixo e estavel, mas o tempo total ate ter o
  resultado e maior (tem a espera na fila e o polling do cliente).
- A retentativa aumenta a latencia no pior caso: 3 tentativas com timeout de 5s mais as
  esperas (0.5s + 1s) daria ~16s. Por isso o disjuntor abre na 3a falha, as proximas
  requisicoes param de pagar esse tempo.
- No deploy tem o cold start do plano gratis (~50s na primeira chamada) e os processos
  dividem 0.1 CPU, entao fica mais lento que local.
- Juntar tudo num container no deploy tira a latencia de rede entre servicos (tudo por
  localhost), mas perde o isolamento.

## Extensoes opcionais que entraram

- CI no GitHub Actions: testes + build das imagens a cada push. O Render faz o deploy
  automatico a cada commit na main (`autoDeploy`), entao fecha o CI/CD.
- Painel simples de metricas em `GET /metricas`.
- Escala manual de workers com `--scale worker=N` (a fila divide a carga).

## Estrutura

```
gateway/        app.py (rotas), auth.py (JWT), limite.py (rate limit), Dockerfile
inferencia/     app.py, modelo.py (do C1.A2), embeddings.py, Dockerfile
worker/         worker.py, Dockerfile
comum/          resiliencia.py, telemetria.py, vetores.py
deploy/         Dockerfile e iniciar.sh do deploy, INSTRUCOES.md
tests/          pytest
docker-compose.yml, render.yaml, .env.example
```
