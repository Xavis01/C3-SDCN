FROM python:3.12-slim

WORKDIR /app

COPY worker/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY comum comum
COPY worker worker

RUN useradd -m app
USER app

# -u pra log sair na hora no docker compose logs
CMD ["python", "-u", "-m", "worker.worker"]
