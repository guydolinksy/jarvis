{{- define "jarvis.codeMode" -}}
{{- $mode := "disabled" -}}
{{- if hasKey .Values.codeExecution "mode" -}}
{{- $mode = .Values.codeExecution.mode -}}
{{- end -}}
{{- if not (has $mode (list "disabled" "nsjail" "microvm")) -}}
{{- fail "codeExecution.mode must be disabled, nsjail or microvm" -}}
{{- end -}}
{{- $mode -}}
{{- end -}}
