{{- define "jarvis.mattermostActionPath" -}}/api/mattermost/action{{- end -}}

{{/* Build the origin from the same Service name and port used by workloads.yaml. */}}
{{- define "jarvis.beOrigin" -}}
{{- $be := .Values.workloads.be -}}
{{- $port := toString (default $be.port $be.servicePort) -}}
{{- if or (not (regexMatch "^[1-9][0-9]{0,4}$" $port)) (gt (int $port) 65535) -}}
{{- fail "BE service port must be an integer from 1 to 65535" -}}
{{- end -}}
{{- printf "http://%s-be:%s" .Release.Name $port -}}
{{- end -}}

{{/* Preserve the configured scheme. Only base URLs may include a path. */}}
{{- define "jarvis.backendTarget" -}}
{{- $url := default .origin .url | required "An HTTP or HTTPS URL is required" | trimSuffix "/" -}}
{{- $suffix := ternary "(/[^?#[:space:]]*)?" "" (default false .allowPath) -}}
{{- $pattern := printf "^https?://([A-Za-z0-9.-]+|\\[[a-fA-F0-9:]+\\])(:[0-9]{1,5})?%s$" $suffix -}}
{{- if not (regexMatch $pattern $url) -}}
{{- fail "Expected an HTTP or HTTPS URL without credentials, query or fragment. Service origins cannot contain paths." -}}
{{- end -}}
{{- $authority := first (splitList "/" (regexReplaceAll "^https?://" $url "")) -}}
{{- $port := trimPrefix ":" (regexFind ":[0-9]+$" $authority) -}}
{{- if and $port (or (lt (int $port) 1) (gt (int $port) 65535)) -}}
{{- fail "Service port must be between 1 and 65535" -}}
{{- end -}}
{{- $url -}}
{{- end -}}
