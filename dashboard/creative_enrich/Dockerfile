# The Creative enrich job (python -m app.creative.enrich) on the whisper base.
ARG BASE
FROM ${BASE}
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY config.json retention_catalog.json ./
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "app.creative.enrich"]
