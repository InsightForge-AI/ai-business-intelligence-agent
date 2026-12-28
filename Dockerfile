FROM python:3.12-slim
# OpenCV, used by the OCR package, needs these two system libraries.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY insightforge ./insightforge
RUN pip install --no-cache-dir ".[ocr]" && useradd --create-home app && mkdir /data && chown app /data
USER app
ENV INSIGHTFORGE_DATA_DIR=/data
VOLUME /data
EXPOSE 8000
HEALTHCHECK CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
CMD ["python", "-m", "insightforge", "--host", "0.0.0.0"]
