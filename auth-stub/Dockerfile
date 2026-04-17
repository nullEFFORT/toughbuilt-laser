FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN pip install --no-cache-dir \
      "fastapi==0.115.0" \
      "uvicorn[standard]==0.30.6" \
      "cryptography==43.0.1"

COPY app.py /app/app.py

EXPOSE 443

CMD ["python", "/app/app.py"]
