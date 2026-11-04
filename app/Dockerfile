FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends iputils-ping \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Default: collector. Override in docker-compose with:
#   command: python main.py        (collector)
#   command: gunicorn app:app ...  (web)
CMD ["python", "main.py"]