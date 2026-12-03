# StdCheck backend for a container host (Hugging Face Spaces "Docker" or any other).
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr poppler-utils \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn
COPY . .
ENV PORT=7860 STDCHECK_DATA=/tmp/stdcheck-data
EXPOSE 7860
# One worker with threads: background jobs and OCR threads share memory on a small free CPU.
CMD ["sh", "-c", "gunicorn -w 1 --threads 4 -t 600 -b 0.0.0.0:${PORT} app:app"]
