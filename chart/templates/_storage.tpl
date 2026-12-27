{{/* Secret references shared by the import workloads and their bundled storage gate. */}}
{{- define "jarvis.storageEnv" -}}
{{- $storage := .Values.storage }}
{{- range $key := list "ENDPOINT" "REGION" "BUCKET" "ACCESS_KEY" "SECRET_KEY" }}
{{- $secret := printf "%s-s3" $.Release.Name }}
{{- if has $key (list "ACCESS_KEY" "SECRET_KEY") }}
{{- $secret = $storage.rustfs.credentialsSecret }}
{{- end }}
- name: JARVIS_S3_{{ $key }}
  valueFrom:
    secretKeyRef:
      name: {{ default $secret $storage.externalSecret | quote }}
      key: JARVIS_S3_{{ $key }}
{{- end }}
{{- with $storage.externalSecret }}
{{- range $key := list "JARVIS_S3_STS_ENDPOINT" "JARVIS_S3_ROLE_ARN" }}
- name: {{ $key }}
  valueFrom:
    secretKeyRef:
      name: {{ $storage.externalSecret | quote }}
      key: {{ $key }}
      optional: true
{{- end }}
{{- end }}
{{- end -}}
