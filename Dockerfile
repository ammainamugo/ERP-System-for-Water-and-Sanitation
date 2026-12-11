# ---- build the React frontend ----
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- Python API serving the API and the built frontend ----
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    DATA_DIR=/data INBOX_DIR=/data/inbox STATIC_DIR=/app/static
WORKDIR /app
# v4.20: Tesseract reads scans and photos so the words in them can be searched (English)
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY backend/tests ./tests
COPY --from=web /web/dist ./static
# 8000 back office · 8001 customer website & web portal · 8002 technician/staff app · 8003 customer mobile app (one process)
EXPOSE 8000 8001 8002 8003
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import urllib.request as u;[u.urlopen(x) for x in ('http://localhost:8000/api/health','http://localhost:8001/api/public/site','http://localhost:8002/api/health','http://localhost:8003/api/health')]"
CMD ["python", "-m", "app.serve", "--host", "0.0.0.0"]
