FROM python:3.13-slim
WORKDIR /app
COPY gs/requirements.txt .
COPY common/ common/
RUN pip install --no-cache-dir -r requirements.txt ./common
COPY gs/*.py gs/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
CMD ["python", "-m", "gs.gs"]
