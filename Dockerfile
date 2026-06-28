FROM python:3.12-slim

# Non-root user — good practice for any container that reaches the cloud
RUN useradd -m appuser
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
RUN mkdir -p generated && chown -R appuser:appuser /srv
USER appuser

ENV PORT=8000
EXPOSE 8000
HEALTHCHECK CMD python -c "import httpx;httpx.get('http://localhost:8000/healthz').raise_for_status()"
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
