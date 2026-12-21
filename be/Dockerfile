FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
COPY --from=common /pyproject.toml /tmp/common/
COPY --from=common /src /tmp/common/src
RUN pip install --no-cache-dir -r requirements.txt /tmp/common
COPY jarvis jarvis
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "jarvis", "api"]
