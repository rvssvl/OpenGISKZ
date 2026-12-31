FROM python:3.12-slim

# Install ffmpeg and minimal system libraries for OpenCV/Pillow
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libgl1 \
    libglib2.0-0 \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Non-root user for defense-in-depth
RUN useradd --create-home --uid 10001 opengiskz

WORKDIR /app/backend
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY data/astana_left_bank_*.geojson /app/data/

RUN mkdir -p /app/data/uploads /app/data/cards && chown -R opengiskz:opengiskz /app

USER opengiskz
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
