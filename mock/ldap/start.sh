#!/bin/sh
set -eu
umask 077
if [ ! -s /data/key.pem ] || [ ! -s /trust/ldap.pem ] || ! openssl x509 -checkend 86400 -noout -in /trust/ldap.pem; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=mock-ldap \
    -addext subjectAltName=DNS:mock-ldap -keyout /data/key.pem -out /trust/ldap.pem
fi
chmod 644 /trust/ldap.pem
printf '%s' "$LDAP_BIND_PASSWORD" >/data/bind
cp /opt/mock/slapd.conf /data/slapd.conf
printf 'rootpw %s\n' "$(slappasswd -T /data/bind)" >>/data/slapd.conf
printf '%s' "$MOCK_USER_PASSWORD" >/data/demo-password
printf '%s' "$MOCK_READER_PASSWORD" >/data/reader
if [ ! -s /data/data.mdb ]; then
  slapadd -f /data/slapd.conf <<LDIF
dn: dc=jarvis,dc=test
objectClass: domain
dc: jarvis

dn: cn=reader,dc=jarvis,dc=test
objectClass: organizationalRole
objectClass: simpleSecurityObject
cn: reader
userPassword: $(slappasswd -T /data/reader)

dn: ou=people,dc=jarvis,dc=test
objectClass: organizationalUnit
ou: people

dn: ou=groups,dc=jarvis,dc=test
objectClass: organizationalUnit
ou: groups
LDIF
fi
slapd -f /data/slapd.conf -h 'ldaps://0.0.0.0:636/' -d 0 &
pid=$!
trap 'kill "$pid"; wait "$pid"' TERM INT
export LDAPTLS_CACERT=/trust/ldap.pem
admin='cn=admin,dc=jarvis,dc=test'
for i in $(seq 1 30); do
  ldapwhoami -x -H ldaps://mock-ldap -D "$admin" -y /data/bind >/dev/null 2>&1 && break
  kill -0 "$pid"
  sleep 1
done
if [ ! -f /data/seeded ]; then
  for group in /jarvis/admins /engineering /devops /management; do
    ldapadd -x -H ldaps://mock-ldap -D "$admin" -y /data/bind <<LDIF
dn: cn=$group,ou=groups,dc=jarvis,dc=test
objectClass: groupOfNames
cn: $group
member: cn=reader,dc=jarvis,dc=test
LDIF
  done
  for uid in admin engineer manager; do
    case "$uid" in
      admin) group=/jarvis/admins ;;
      engineer) group=/engineering ;;
      manager) group=/management ;;
    esac
    printf '%s' "$uid" >/data/initial
    PASSWORD_FILE=/data/initial sh /opt/mock/add-user "$uid" "$group"
  done
  rm /data/initial
  touch /data/seeded
fi
wait "$pid"
