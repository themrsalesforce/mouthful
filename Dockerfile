FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/var/lib/morselogue \
    PORT=8793
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 morselogue \
    && useradd --uid 10001 --gid 10001 --no-create-home morselogue \
    && install -d -o morselogue -g morselogue /var/lib/morselogue
COPY administration.py app.py agent_links.py meal_ai.py journal.py photos.py operations.py openapi.json ./
COPY static/ ./static/
COPY templates/ ./templates/
USER morselogue
EXPOSE 8793
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 150 app:app"]
