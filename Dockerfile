FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libjpeg62-turbo zlib1g libxml2 libxslt1.1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY web2wap ./web2wap

RUN useradd --system --no-create-home web2wap
USER web2wap

EXPOSE 8080

# Single worker with multiple threads keeps the in-memory link/page TokenStore shared.
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "8", "web2wap.wsgi:app"]
