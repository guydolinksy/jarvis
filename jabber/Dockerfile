FROM python:3.12-slim
WORKDIR /app
COPY jabber/requirements.txt .
COPY common/ /tmp/common/
RUN pip install --no-cache-dir -r requirements.txt /tmp/common
COPY jabber/connector.py jabber/inbound.py jabber/rooms.py jabber/directory.py .
EXPOSE 8000
USER 10001:10001
CMD ["python", "-B", "connector.py"]
