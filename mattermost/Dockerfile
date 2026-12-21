FROM python:3.13-slim
WORKDIR /app
COPY common/ /app/common/
RUN python -m pip install --no-cache-dir /app/common
COPY mattermost/worker.py mattermost/direct.py mattermost/transport.py mattermost/actions.py ./
USER 10001:10001
CMD ["python", "-Bu", "worker.py"]
