FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
COPY --from=common /pyproject.toml /tmp/common/
COPY --from=common /src /tmp/common/src
RUN pip install --no-cache-dir -r requirements.txt /tmp/common
COPY service.py .
ENV PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "service:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
