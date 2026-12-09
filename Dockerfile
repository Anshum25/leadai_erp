FROM python:3.12-slim-bookworm
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 CRAWL4AI_NO_CLOUD_NOTICE=1 LEADAI_DATA=/data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m playwright install --with-deps chromium
COPY app ./app
COPY run.py .
CMD ["python", "run.py"]
