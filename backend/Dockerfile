# API image (task 4.1). Build + run via docker-compose.yml (service "api"), or from the REPO ROOT:
#   docker build -f backend/Dockerfile -t ocp-api .
# Python 3.11 = project version (D-020). "slim" = small Debian base.
FROM python:3.11-slim

# No .pyc files in the image; logs go straight to `docker compose logs`.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first: Docker caches this layer, so code edits don't reinstall them.
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Only the source code (backend/Dockerfile.dockerignore keeps data, models, .env out of the context).
# Models are mounted at runtime (docker-compose: ./models -> /app/models, read-only, task 4.3).
COPY backend/ ./backend/
# The API reads plates with ml/vision/plate_reader.py, and the demo seed (backend/database/seed_demo.py)
# uses ml/data_prep/generator.py + ml/configs/generator.yaml.
COPY ml/ ./ml/

# Run as a normal user, not root.
RUN useradd --create-home appuser
USER appuser

EXPOSE 8000

# Docker marks the container "unhealthy" if /health stops returning 200.
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=4)"

# PORT lets a cloud host choose the port (task 6.3); 8000 locally.
# exec: uvicorn replaces the shell, so it receives the stop signal and shuts down cleanly.
CMD ["sh", "-c", "exec uvicorn backend.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
