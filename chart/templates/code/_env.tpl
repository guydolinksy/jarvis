{{- define "jarvis.codeEnv" -}}
{{- $role := .role }}
{{- $root := .root }}
{{- $prefix := printf "http://%s-code" $root.Release.Name }}
{{- $keys := list }}
{{- if ne $role "runner" }}
{{- $keys = append $keys "REDIS_PASSWORD" }}
{{- if ne $role "redis" }}
{{- $keys = append $keys "CODEAPI_INTERNAL_SERVICE_TOKEN" }}
- {name: REDIS_HOST, value: "{{ $root.Release.Name }}-code-redis"}
- {name: REDIS_PORT, value: "6379"}
{{- end }}
{{- end }}
{{- if has $role (list "api" "worker" "runner" "gateway") }}
- {name: CODEAPI_HARDENED_SANDBOX_MODE, value: "true"}
{{- end }}
{{- if has $role (list "api" "worker" "runner") }}
- {name: EGRESS_GATEWAY_URL, value: "{{ $prefix }}-gateway:3190"}
{{- end }}
{{- if has $role (list "api" "worker") }}
- {name: LOCAL_MODE, value: "false"}
- {name: CODEAPI_EXECUTION_PROFILE, value: default}
- {name: CODEAPI_AUTH_PROVIDER, value: librechat-jwt}
{{- end }}
{{- if eq $role "api" }}
{{- $keys = append $keys "CODEAPI_JWT_PUBLIC_KEY" }}
- {name: SERVICE_PORT, value: "3112"}
- {name: CODEAPI_JWT_KID, value: jarvis-code}
- {name: CODEAPI_JWT_ALLOWED_ALGS, value: EdDSA}
- {name: CODEAPI_JWT_ISSUER, value: librechat}
- {name: CODEAPI_JWT_AUDIENCE, value: codeapi}
- {name: FILE_SERVER_URL, value: "{{ $prefix }}-files:3000"}
- {name: TOOL_CALL_SERVER_URL, value: "{{ $prefix }}-tools:3033"}
{{- else if eq $role "worker" }}
{{- $keys = append $keys "CODEAPI_EXECUTION_MANIFEST_PRIVATE_KEY" }}
- {name: WORKER_HEALTH_PORT, value: "3113"}
- {name: SANDBOX_ENDPOINT, value: "{{ $prefix }}-runner:2000/api/v2"}
- {name: PYTHON_CONCURRENCY, value: "1"}
- {name: OTHER_CONCURRENCY, value: "1"}
{{- else if eq $role "gateway" }}
{{- $keys = append $keys "CODEAPI_EGRESS_GRANT_SECRET" }}
- {name: SERVICE_NAME, value: egress-gateway}
- {name: CODEAPI_EGRESS_LEDGER_REQUIRED, value: "true"}
- {name: EGRESS_GATEWAY_PORT, value: "3190"}
- {name: EGRESS_GATEWAY_FILE_SERVER_URL, value: "{{ $prefix }}-files:3000"}
- {name: EGRESS_GATEWAY_TOOL_CALL_SERVER_URL, value: "{{ $prefix }}-tools:3033"}
{{- else if eq $role "tools" }}
- {name: TOOL_CALL_SERVER_PORT, value: "3033"}
- {name: TOOL_CALL_REQUEST_TIMEOUT, value: "300000"}
- {name: TOOL_CALL_SESSION_EXPIRY, value: "600"}
{{- else if eq $role "files" }}
{{- $keys = concat $keys (list "MINIO_ACCESS_KEY" "MINIO_SECRET_KEY") }}
- {name: FILE_SERVER_PORT, value: "3000"}
{{- if $root.Values.storage.externalSecret }}
{{- $s := $root.Values.codeExecution.externalS3 }}
- {name: MINIO_ENDPOINT, value: {{ required "Set codeExecution.externalS3.host" $s.host | quote }}}
- {name: MINIO_PORT, value: {{ $s.port | quote }}}
- {name: MINIO_USE_SSL, value: "true"}
- {name: MINIO_BUCKET, value: {{ required "Set codeExecution.externalS3.bucket" $s.bucket | quote }}}
- {name: MINIO_REGION, value: {{ $s.region | quote }}}
{{- else }}
- {name: MINIO_ENDPOINT, value: "{{ $root.Release.Name }}-rustfs"}
- {name: MINIO_PORT, value: "9000"}
- {name: MINIO_USE_SSL, value: "false"}
- {name: MINIO_BUCKET, value: jarvis-code}
- {name: MINIO_REGION, value: us-east-1}
{{- end }}
{{- else if eq $role "runner" }}
{{- $keys = append $keys "SANDBOX_EXECUTION_MANIFEST_PUBLIC_KEY" }}
- {name: KVM_ENABLED, value: {{ eq $root.Values.codeExecution.mode "microvm" | quote }}}
{{- if eq $root.Values.codeExecution.mode "microvm" }}
- {name: LAUNCHER_PACKAGES_HOST, value: /disabled-host-packages}
- {name: LAUNCHER_VCPUS, value: "2"}
- {name: LAUNCHER_RAM_MIB, value: "2048"}
{{- end }}
- {name: SANDBOX_PACKAGES_DIRECTORY, value: /pkgs}
- {name: SANDBOX_DISABLE_NETWORKING, value: "true"}
- {name: SANDBOX_PER_JOB_UIDS, value: "true"}
- {name: SANDBOX_MAX_CONCURRENT_JOBS, value: "2"}
- {name: SANDBOX_REQUIRE_EGRESS_MANIFEST, value: "true"}
- {name: SANDBOX_ALLOWED_LOCAL_NETWORK_PORT, value: "3190"}
- {name: SANDBOX_FORWARD_TARGET, value: "{{ $root.Release.Name }}-code-gateway:3190"}
{{- end }}
{{- range $key := $keys }}
- name: {{ $key }}
  valueFrom:
    secretKeyRef: {name: {{ $root.Values.codeExecution.existingSecret | quote }}, key: {{ $key }}}
{{- end }}
{{- end -}}
