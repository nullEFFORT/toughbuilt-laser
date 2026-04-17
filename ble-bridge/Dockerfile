FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        bluez \
        bluetooth \
        bluez-tools \
        dbus \
        rfkill \
        libglib2.0-0 \
        libdbus-1-3 \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bridge.py laser_decode.py entrypoint.sh ./
RUN chmod +x /app/entrypoint.sh

ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["/app/entrypoint.sh"]
