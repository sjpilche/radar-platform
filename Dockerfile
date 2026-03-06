FROM python:3.11-slim

WORKDIR /app

# Install dependencies first (cached layer)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create data directory for SQLite
RUN mkdir -p /app/data

# Expose Streamlit port
EXPOSE 8501

# Health check
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')" || exit 1

# Initialize DB, seed sample data, then launch dashboard
CMD ["sh", "-c", "\
    python -c 'from radar.db.database import init_db; init_db()' && \
    python main.py --seed 2>/dev/null; \
    streamlit run radar/dashboard/app.py \
        --server.port=8501 \
        --server.address=0.0.0.0 \
        --server.headless=true \
        --theme.base=dark \
        --browser.gatherUsageStats=false \
"]
