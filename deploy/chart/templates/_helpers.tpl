{{- define "interlock.pod" -}}
automountServiceAccountToken: false
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  fsGroup: 10001
  seccompProfile: {type: RuntimeDefault}
{{- end }}
{{- define "interlock.container" -}}
image: "{{ .Values.image.repository }}:{{ .Values.image.tag }}"
imagePullPolicy: {{ .Values.image.pullPolicy }}
ports: [{containerPort: 8000}]
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities: {drop: [ALL]}
readinessProbe:
  httpGet: {path: /healthz, port: 8000}
  periodSeconds: 5
livenessProbe:
  httpGet: {path: /healthz, port: 8000}
  periodSeconds: 10
  timeoutSeconds: 5
resources: {{- toYaml .Values.resources | nindent 2 }}
{{- end }}
{{- define "interlock.env" -}}
- {name: INTERLOCK_PORT, value: "8000"}
- {name: INTERLOCK_POLICY, value: /config/policy.json}
- {name: INTERLOCK_REGISTRY, value: /config/registry.json}
- {name: INTERLOCK_ISSUER_KEY_FILE, value: /config/issuer.pem}
- {name: INTERLOCK_STOPPED, value: /stopped}
- {name: INTERLOCK_ISSUER, value: {{ required "set issuer" .Values.issuer | quote }}}
- {name: INTERLOCK_APPROVALS_URL, value: {{ .Values.approvalsUrl | quote }}}
{{- with .Values.otlpEndpoint }}
- {name: OTEL_EXPORTER_OTLP_ENDPOINT, value: {{ . | quote }}}
- {name: OTEL_METRIC_EXPORT_INTERVAL, value: {{ $.Values.metricInterval | quote }}}
{{- end }}
{{- end }}
{{- define "interlock.secret" -}}
- name: INTERLOCK_{{ .name }}
  valueFrom: {secretKeyRef: {name: {{ required "set existingSecret" .root.Values.existingSecret }}, key: {{ .name }}}}
{{ end }}
