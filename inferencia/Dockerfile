FROM python:3.12-slim

WORKDIR /app

COPY inferencia/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY comum comum
COPY inferencia inferencia

# treina o modelo no build, assim o container ja sobe com ele pronto
RUN python -m inferencia.modelo

RUN useradd -m app && chown -R app /app
USER app

EXPOSE 8001
CMD ["uvicorn", "inferencia.app:app", "--host", "0.0.0.0", "--port", "8001"]
