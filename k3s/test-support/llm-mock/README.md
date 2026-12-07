# Agent SRE LLM Mock (manual test support)

This Kustomize directory is a manual test-support overlay. It is not included in a GitLab deployment path or any Agent base/overlay. The mock uses the public, digest-pinned Python 3.14 slim image from `AI/agent-server/Dockerfile`, with its stdlib-only server mounted from the generated ConfigMap. No Docker build, private registry, ECR pull, or image push is required for the mock.

The Deployment selects only nodes labeled `saddallar-role=test-support` and tolerates only the two explicit control-plane `NoSchedule` taints. Apply this label to the intended control-plane node only after checking node labels and taints; do not remove taints. Confirm `app-01` through `app-03` do not have the test-support label before scheduling the mock.

## A. Check and label the control-plane node

Run these commands from an operator terminal with the intended kubeconfig/context. They are instructions only; the implementation work does not execute them.

```bash
kubectl get nodes -o custom-columns=NAME:.metadata.name,TAINTS:.spec.taints,LABELS:.metadata.labels
kubectl label node <CONTROL_PLANE_NODE> saddallar-role=test-support
kubectl get nodes app-01 app-02 app-03 -o custom-columns=NAME:.metadata.name,TEST_SUPPORT:.metadata.labels.saddallar-role
kubectl get nodes -l saddallar-role=test-support -o wide
```

Check that the three app nodes show no `test-support` value and that the selector lists only the intended control-plane node. Record whether the label existed before this test so only a label added for this procedure is removed during cleanup. The scheduling rule is the dedicated node label plus the Deployment's `nodeSelector`; the narrow tolerations permit scheduling through the control-plane taints without removing them.

## B. Apply and remove the mock

Use a kube context authorized for the existing `saddallar` namespace. `kubectl apply -k` invokes local Kustomize rendering and submits these test-support resources; it is not part of CI.

```bash
kubectl apply -k k3s/test-support/llm-mock
kubectl -n saddallar rollout status deploy/llm-mock
kubectl -n saddallar get pod -l app=llm-mock -o wide
kubectl delete -k k3s/test-support/llm-mock
```

Confirm the pod's `NODE` is the control-plane node before proceeding. The generated ConfigMap name is content-hashed and Kustomize rewrites the Deployment reference.

## C. Test window prerequisites

- Set the GitLab project variable `DEPLOY_FREEZE=true` for the experiment window so a Dev push cannot replace the Agent runtime with production config.
- Notify users: while the Agent uses this config, real user AI responses also come from the deterministic mock. The mock answers every `RouteDecision` with `stock_analysis`, so any question (news, portfolio, order) takes the stock-analysis path during the window.
- Keep the separate LLM mock Deployment on the test-support control-plane node. Do not label app nodes and do not change taints.
- The mock's configured delay starts at `0` ms. Change it only for an intentional latency experiment. The delay applies per LLM call; the P0 stock path makes two calls per message (`RouteDecision`, `StockAnalysisIntent`), so per-message LLM time is about 2 × `LLM_MOCK_DELAY_MS`.

## D. Point Agent runtime at the mock

Create temporary inputs outside the repository; do not commit these files. The production config file remains unchanged. The config's `GMS_BASE_URL` is replaced with the ClusterIP Service base URL; Agent code appends `/api.openai.com/v1` through its existing `openai_base_url()` function.

```bash
umask 077
sed 's#^GMS_BASE_URL=.*#GMS_BASE_URL=http://llm-mock:8000#' \
  k3s/agent-server/env/prod.config.env > /tmp/agent-loadtest.config.env
printf 'GMS_API_KEY=mock-key\n' > /tmp/agent-loadtest.secret.env
chmod 600 /tmp/agent-loadtest.config.env /tmp/agent-loadtest.secret.env
```

Confirm the image already used by the Agent Deployment:

```bash
kubectl -n saddallar get deploy agent-server -o jsonpath='{.spec.template.spec.containers[0].image}'
```

From a checkout on the machine whose kube context targets this cluster, with `kubectl` and `kustomize` on `PATH`, use the existing runtime generator/deployer contract:

```bash
KUBE_NAMESPACE=saddallar DEPLOY_PROFILE=ha \
AI_RUNTIME_CONFIG_ENV_FILE=/tmp/agent-loadtest.config.env \
AGENT_PROD_SECRET_ENV=/tmp/agent-loadtest.secret.env \
SERVICE_IMAGE=<IMAGE_RETURNED_ABOVE> \
./k3s/runtime/scripts/deploy-ai-runtime.sh agent-server
```

The deploy script calls `materialize-ai-runtime-inputs.sh agent-server ha`, generates the hashed ConfigMap and Secret, renders the HA overlay, validates the selected resources, applies them, verifies the rollout and generated references, then cleans its generated inputs. Do not run these commands from this implementation task. The production deployment script and config were not changed.

## E. Verify the mock path

Check the mock's own health endpoint:

```bash
kubectl -n saddallar exec deploy/llm-mock -- python -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8000/health").read().decode())'
```

Check Agent Worker DNS/network reachability to the Service from inside a Worker pod:

```bash
kubectl -n saddallar exec deploy/agent-worker -- /opt/venv/bin/python -c 'import urllib.request; print(urllib.request.urlopen("http://llm-mock:8000/health").read().decode())'
```

Send one normal test chat request through the application and inspect the mock's schema-only access records:

```bash
kubectl -n saddallar logs deploy/llm-mock
```

For the P0 stock path, expect JSON log records with `schema_or_scenario` equal to `RouteDecision` and `StockAnalysisIntent`. Logs intentionally omit prompts and Authorization credentials. This check confirms the LLM requests reached the mock; deterministic stock/MCP tools remain the Agent's existing path and are not simulated by this mock.

## F. Restore production configuration

After the experiment, restore the normal Agent config and key through the existing GitLab operator flow, then remove the test mock:

1. In GitLab Dev, run the pipeline with `OPS_TARGET=agent-server` and run the `agent-deploy` job so the production config and configured GMS key are materialized again.
2. Verify the Agent rollout and generated ConfigMap/Secret references through that deployment flow.
3. Run `kubectl delete -k k3s/test-support/llm-mock`.
4. If this procedure added the control-plane label, remove only that label with `kubectl label node <CONTROL_PLANE_NODE> saddallar-role-`.
5. Delete `/tmp/agent-loadtest.config.env` and `/tmp/agent-loadtest.secret.env` after restoration.
6. Release `DEPLOY_FREEZE` only after the full experiment and restoration are complete.

Do not use a local direct `ops` or `kubectl apply` action to restore Agent production settings. Use the GitLab operator flow above.

## G. Change the fixed delay

For an intentional fixed mock latency, set the Deployment environment variable and wait for its rollout:

```bash
kubectl -n saddallar set env deploy/llm-mock LLM_MOCK_DELAY_MS=100
kubectl -n saddallar rollout status deploy/llm-mock
```

The delay applies only to `/chat/completions`. `/health`, `/metrics` and 404 responses are never delayed, so probes (2 s timeout) keep passing and the rollout finishes even with delays above 2 s. Confirm the value the serving Pod actually uses from its first log line (`server_started` ... `delay_ms`).
The delay also affects health probes. Keep it below probe timeouts or probes can fail. Reset it to `0` after the delay experiment.
