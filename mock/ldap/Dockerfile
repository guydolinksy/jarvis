FROM debian:bookworm-slim
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends slapd ldap-utils openssl && rm -rf /var/lib/apt/lists/*
COPY start.sh add-user slapd.conf /opt/mock/
CMD ["sh", "/opt/mock/start.sh"]
