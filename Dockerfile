# StdCheck backend for a container host (Render, or any other).
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr poppler-utils \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PORT=10000 STDCHECK_DATA=/tmp/stdcheck-data STDCHECK_OCR_THREADS=1 MALLOC_ARENA_MAX=2
WORKDIR /home/user/app
COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn
COPY --chown=user . .
EXPOSE 10000
# One worker with threads: the cloud-copy thread and OCR threads share memory on a small free CPU.
CMD ["sh", "-c", "gunicorn -w 1 --threads 4 -t 600 -b 0.0.0.0:${PORT} app:app"]
