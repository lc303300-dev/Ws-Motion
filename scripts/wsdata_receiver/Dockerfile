FROM python:3.12-slim
RUN pip install --no-cache-dir fastapi==0.165.1 uvicorn==0.55.0
WORKDIR /app
COPY receiver.py .
CMD ["python", "-B", "-m", "uvicorn", "receiver:app", "--host", "0.0.0.0", "--port", "8080", "--limit-concurrency", "16", "--no-access-log", "--no-proxy-headers"]
