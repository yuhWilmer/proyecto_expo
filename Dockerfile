FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Instala dependencias primero para aprovechar la caché de capas de Docker
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copia únicamente el código y recursos necesarios (secretos excluidos en .dockerignore)
COPY app/ ./app/
COPY prompts/ ./prompts/
COPY data/ ./data/

ENTRYPOINT ["python", "-m", "app.worker"]
