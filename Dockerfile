FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    APP_ENV=production PORT=8080

WORKDIR /app/backend
RUN useradd --create-home --uid 10001 app
COPY backend/requirements.txt .
RUN pip install -r requirements.txt
COPY --chown=app:app backend/ /app/backend/
COPY --chown=app:app frontend/ /app/frontend/
RUN chmod +x docker-entrypoint.sh
USER app

EXPOSE 8080
ENTRYPOINT ["./docker-entrypoint.sh"]
# gthread workers keep long job requests (Cloud Tasks) alive; --timeout 0 never kills a busy worker.
CMD ["sh", "-c", "exec gunicorn wsgi:app --bind 0.0.0.0:${PORT} --workers ${WEB_WORKERS:-2} --threads ${WEB_THREADS:-8} --worker-class gthread --timeout 0 --graceful-timeout 30 --access-logfile -"]
