FROM python:3.11-slim
WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY src /app/src
RUN mkdir -p /data
EXPOSE 24721
CMD ["python", "-m", "manifestflow", "--db", "/data/dispatch.sqlite", "serve", "--host", "0.0.0.0", "--port", "24721"]
