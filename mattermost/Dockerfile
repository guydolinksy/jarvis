FROM python:3.13-slim
WORKDIR /app
RUN mkdir /data && chown 10001:10001 /data
COPY worker.py .
USER 10001:10001
CMD ["python", "-Bu", "worker.py"]
