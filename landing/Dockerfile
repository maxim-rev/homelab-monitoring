# The site at lab-edge.de. The code is copied to /srv/landing and imported as the
# package `landing`, so its config.py and app.py never clash with the ones in app/ (v1).
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY . /srv/landing

RUN useradd --system --no-create-home --shell /usr/sbin/nologin site
USER site

EXPOSE 8000

# One worker with threads: the status cache and the time of the last successful
# update live in the process, so every visitor sees the same ones.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "4", "--access-logfile", "-", "landing.app:create_app()"]
