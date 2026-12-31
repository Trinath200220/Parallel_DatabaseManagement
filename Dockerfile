# Multi-stage optimized Dockerfile for High-Availability Parallel Database System
FROM python:3.11-slim

# Prevent Python from writing .pyc files and enable unbuffered logging
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install minimal OS dependencies required for healthcheck, PostgreSQL, and headless Chromium report rendering
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq5 \
    chromium \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies first for caching efficiency
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy application source code and configuration
COPY app/ ./app/
COPY .env ./
COPY README.md ./

# Create a non-privileged user and switch to it for container security
RUN adduser --disabled-password --gecos "" appuser && \
    chown -R appuser:appuser /app
USER appuser

# Expose web server port
EXPOSE 8000

# Docker native container health check
HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/api/cluster/status || exit 1

# Launch FastAPI with Uvicorn production server
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
