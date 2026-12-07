# MCP Server runtime configuration

`prod.config.env` is the tracked, non-secret production desired state.
Production runs in `MCP_MODE=live` with `TRADING_ENABLED=false` and
`DEV_MODE=false`. Live mode enables the database, Redis, and KIS read-side
integrations used by Agent workflows, while actual order execution remains
owned by the Java Backend and cannot be initiated through MCP.

`prod.secret.env` is ignored. In GitLab, create the File variable
`MCP_PROD_SECRET_ENV`. Production live mode requires `DATABASE_URL`,
`REDIS_URL`, and one or more `APPKEY_ENC_KEY_V<n>` values; the direct `KIS_APPKEY`,
`KIS_APPSECRET`, and `KIS_CANO` settings are local `kis_smoke.py` inputs, not
the server runtime credential path.

CI materializes the file only under the selected overlay's `.generated/`
directory, renders hashed ConfigMap/Secret names, and removes sensitive
temporary files on every outcome. The Service is ClusterIP-only and no Ingress
is created.
