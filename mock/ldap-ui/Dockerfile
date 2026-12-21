FROM debian:bookworm-slim
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends phpldapadmin apache2 libapache2-mod-php php-ldap && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /etc/ldap && sed -i 's|127.0.0.1|ldaps://mock-ldap:636|g;s|dc=example,dc=com|dc=jarvis,dc=test|g;s|My LDAP Server|Jarvis LDAP|g' /etc/phpldapadmin/config.php && \
    sed -i 's|Alias /phpldapadmin |Alias /local/ldap |' /etc/phpldapadmin/apache.conf && \
    echo 'TLS_CACERT /trust/ldap.pem' >> /etc/ldap/ldap.conf && \
    echo 'session.cookie_path=/local/ldap/' >> /etc/php/8.2/apache2/php.ini
CMD ["apache2ctl", "-D", "FOREGROUND"]
