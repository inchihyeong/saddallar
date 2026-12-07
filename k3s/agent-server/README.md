# Agent runtime configuration

`prod.config.env` is the tracked, non-secret production desired state. It
uses the internal MCP Service endpoint `http://mcp-server:8000/mcp`; localhost
is only valid for local development.

`prod.secret.env` is ignored. In GitLab, create the File variable
`AGENT_PROD_SECRET_ENV` containing `GMS_API_KEY`. CI treats the variable value
as a temporary file path, materializes it only under the selected overlay's
`.generated/` directory, renders a hashed Secret, then removes the inputs and
rendered manifest.

One Agent image supplies two independent workloads:

- `agent-server` runs the image default, `uvicorn app.main:app`, and is exposed
  only by the internal `agent-server` ClusterIP Service.
- `agent-worker` overrides the command with
  `/opt/venv/bin/python -m app.worker`. It consumes `ai.chat.request` as a
  member of `ai-chat-workers` and publishes `ai.chat.events`. It has no Service
  or Ingress.

Both Deployments use the same image tag and the same hashed
`saddallar-agent-config-<hash>` and `saddallar-agent-secret-<hash>` references.
The worker therefore receives the Kafka, MCP, LLM, and secret configuration
from the existing Agent generators without a second configuration family.

The `low-cost` overlay runs one API Pod and one worker Pod. The `ha` overlay
runs three API Pods and three worker Pods; the worker maximum matches the three
partitions of `ai.chat.request`, and all workers share the same consumer group.

The worker's built-in health server exposes `/health` on port 8002. Its probes
check that the worker process and consumer loop are alive without turning a
temporary Kafka connectivity issue into a Pod restart loop.

The shared Agent deploy script applies one rendered graph, then requires both
`agent-server` and `agent-worker` rollouts and their image/config/secret
reference verification to succeed. Agent/MCP generated-resource pruning is
not implemented in the current runtime deployer; the Backend/Redis pruning
policy does not select Agent resources.
