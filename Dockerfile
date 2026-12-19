# Stage 1: Build the React/Vite frontend
FROM node:22-alpine AS frontend-builder
WORKDIR /build/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# Stage 2: Production Flask + WebSocket server serving API and built frontend
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_ENV=production \
    PORT=8080

WORKDIR /app/backend

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY backend/ ./
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

ENV FRONTEND_DIST_DIR=/app/frontend/dist

EXPOSE 8080

# Single gthread worker with multiple threads keeps flask-sock WebSockets and HTTP concurrent
# without sharing DB connection pools across forked processes.
CMD ["sh", "-c", "exec gunicorn --worker-class gthread --workers 1 --threads 16 --timeout 0 --bind 0.0.0.0:${PORT:-8080} run:app"]
