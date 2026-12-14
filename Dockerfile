FROM python:3.12-slim

WORKDIR /app

COPY requirements-bot.txt .
RUN pip install --no-cache-dir -r requirements-bot.txt

COPY bot/ ./bot/
COPY data/transcripts_db.json ./data/transcripts_db.json
COPY data/audio/ ./data/audio/
COPY data/part2/transcripts_db.json ./data/part2/transcripts_db.json
COPY data/part2/audio/ ./data/part2/audio/

ENV PYTHONUNBUFFERED=1

CMD ["python", "bot/main.py"]
