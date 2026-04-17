FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        openscad \
        xvfb \
        xauth \
        libgl1 \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py openscad_runner.py scad_ops.py ./
COPY web ./web

ENV PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    HOST=0.0.0.0 \
    PORT=8787

EXPOSE 8787
CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8787"]
