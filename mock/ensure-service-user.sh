# Only the bundled directory uses this disposable, unprivileged account.
export LDAPTLS_CACERT=/trust/ldap.pem
dn='uid=jarvis,ou=people,dc=jarvis,dc=test'
set -- -x -H ldaps://mock-ldap -D cn=admin,dc=jarvis,dc=test -y /data/bind
if ldapsearch "$@" -LLL -s base -b "$dn" 1.1 >/dev/null 2>&1; then
  exit 0
else
  status=$?
  [ "$status" = 32 ] || exit "$status"
fi
password_file=$(mktemp)
trap 'rm -f "$password_file"' EXIT
printf '%s' jarvis > "$password_file"
hash=$(slappasswd -T "$password_file")
ldapadd "$@" <<LDIF
dn: $dn
objectClass: inetOrgPerson
uid: jarvis
cn: Jarvis
sn: Jarvis
mail: jarvis@example.test
userPassword: $hash
LDIF
