FROM python:3.12-slim
# OpenCV, used by the OCR package, needs these two system libraries.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY insightforge ./insightforge
RUN pip install --no-cache-dir ".[ocr]" && useradd --create-home app
ENV INSIGHTFORGE_DATA_DIR=/data HOME=/home/app
EXPOSE 8000
HEALTHCHECK CMD ["python", "-c", "import os, urllib.request as u; u.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", 8000)}/api/health', timeout=4)"]
# Hosts often mount storage owned by root. Hand it to the app user, then drop root for good.
CMD ["sh", "-c", "mkdir -p /data && chown -R app:app /data && exec setpriv --reuid=app --regid=app --init-groups python -m insightforge --host 0.0.0.0"]
