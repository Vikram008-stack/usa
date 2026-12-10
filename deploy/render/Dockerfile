# ANCHORLINE always-on worker (Render Background Worker). Build context = repository root.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 TZ=UTC
WORKDIR /app
COPY requirements-worker.txt .
RUN pip install -r requirements-worker.txt
COPY anchorline ./anchorline
COPY anchorline_app ./anchorline_app
COPY deploy/render/bootstrap.py ./bootstrap.py
# state (database + research files) lives on the persistent disk mounted at /data; nothing secret is baked into the image
CMD ["python", "bootstrap.py"]
