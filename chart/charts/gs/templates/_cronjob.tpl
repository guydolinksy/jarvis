{{- define "jarvis.gs.cronjob" -}}
{{- $g := .Values.gs -}}
{{- if lt (int $g.ttlSeconds) 60 }}{{ fail "gs.ttlSeconds must be at least 60" }}{{ end -}}
{{- $image := $g.image -}}
{{- $prefix := .Values.global.imagePrefix -}}
{{- if hasKey $image "prefix" }}{{ $prefix = $image.prefix }}{{ end -}}
{{- if and $prefix (not (hasSuffix "/" $prefix)) }}{{ fail "Image prefixes must end with /" }}{{ end -}}
{{- $env := dict "ORG_ID" (required "Set gs.orgId" $g.orgId) "GS_TTL" $g.ttlSeconds -}}
{{- $keys := list "LDAP_BIND_DN" "LDAP_BIND_PASSWORD" -}}
{{- $_ := set $env "LDAP_URL" (required "Set gs.ldap.url" $g.ldap.url) -}}
{{- $_ := set $env "LDAP_BASE_DN" (required "Set gs.ldap.baseDN" $g.ldap.baseDN) -}}
{{- $_ := set $env "LDAP_GROUP_BASE_DN" (default $g.ldap.baseDN $g.ldap.groupBaseDN) -}}
{{- $_ := set $env "LDAP_GROUP_FILTER" (required "Set gs.ldap.groupFilter" $g.ldap.groupFilter) -}}
{{- $_ := set $env "LDAP_GROUP_ID_ATTR" (required "Set gs.ldap.groupIdAttribute" $g.ldap.groupIdAttribute) -}}
{{- $_ := set $env "LDAP_GROUP_NAME_ATTR" (required "Set gs.ldap.groupNameAttribute" $g.ldap.groupNameAttribute) -}}
{{- if not (contains "{group}" (required "Set gs.ldap.userFilter" $g.ldap.userFilter)) }}{{ fail "gs.ldap.userFilter must include {group}" }}{{ end -}}
{{- $_ := set $env "LDAP_USER_FILTER" $g.ldap.userFilter -}}
{{- $_ := set $env "LDAP_NAME_ATTR" (required "Set gs.ldap.nameAttribute" $g.ldap.nameAttribute) -}}
{{- $_ := set $env "LDAP_EMAIL_ATTR" (required "Set gs.ldap.emailAttribute" $g.ldap.emailAttribute) -}}
{{- if $g.caSecret }}{{ $_ := set $env "GS_CA_FILE" "/etc/gs/ca.crt" }}{{ end -}}
apiVersion: batch/v1
kind: CronJob
metadata:
  name: {{ printf "%s-gs" .Release.Name | trunc 52 | trimSuffix "-" }}
  namespace: {{ .Release.Namespace | quote }}
spec:
  schedule: {{ $g.schedule | quote }}
  concurrencyPolicy: Forbid
  successfulJobsHistoryLimit: 1
  failedJobsHistoryLimit: 3
  jobTemplate:
    spec:
      backoffLimit: 1
      activeDeadlineSeconds: {{ $g.activeDeadlineSeconds }}
      template:
        metadata:
          labels:
            app.kubernetes.io/instance: {{ .Release.Name }}
            jarvis.io/component: gs
        spec:
          restartPolicy: Never
          automountServiceAccountToken: false
          securityContext: {{ toJson .Values.podSecurityContext }}
          imagePullSecrets: {{ toJson .Values.imagePullSecrets }}
          nodeSelector: {{ toJson .Values.nodeSelector }}
          tolerations: {{ toJson .Values.tolerations }}
          affinity: {{ toJson .Values.affinity }}
          containers:
            - name: gs
              image: {{ printf "%s%s:%s" $prefix $image.repository $image.tag | quote }}
              imagePullPolicy: {{ default .Values.imagePullPolicy $image.pullPolicy }}
              securityContext: {{ toJson .Values.containerSecurityContext }}
              resources: {{ toJson .Values.resources }}
              env:
                {{- range $name, $value := $env }}
                - name: {{ $name }}
                  value: {{ $value | quote }}
                {{- end }}
                {{- range $key := list "MONGO_URL" "ENCRYPTION_KEY" }}
                - name: {{ $key }}
                  valueFrom:
                    secretKeyRef:
                      name: {{ required "Set gs.databaseSecret" $g.databaseSecret | quote }}
                      key: {{ $key }}
                {{- end }}
                {{- range $key := $keys }}
                - name: {{ $key }}
                  valueFrom:
                    secretKeyRef:
                      name: {{ required "Set gs.directorySecret" $g.directorySecret | quote }}
                      key: {{ $key }}
                {{- end }}
              {{- if $g.caSecret }}
              volumeMounts:
                - {name: directory-ca, mountPath: /etc/gs, readOnly: true}
          volumes:
            - name: directory-ca
              secret:
                secretName: {{ $g.caSecret | quote }}
                items: [{key: ca.crt, path: ca.crt}]
              {{- end }}
{{- end -}}
