## Ping Pong

### Endpoints

- `GET /` increments the PostgreSQL-backed counter and returns `pong <count>`.
- `GET /pings` returns the current count for the Log Output application.
- `GET /readyz` returns `200` when a fresh PostgreSQL `SELECT 1` succeeds, or `503` when the database cannot be reached or the query fails.

The Istio gateway rewrites `GET /pingpong` to `GET /` before forwarding it to Ping Pong. Kubernetes checks readiness at `/readyz`, which leaves the counter unchanged.

### Deployment

On a push to `main`, the workflow applies the shared `ping-pong` Argo CD Application. It syncs Ping Pong and its PostgreSQL StatefulSet to the `exercises` namespace alongside [Log Output](../log_output/README.md#deployment) and Greeter.

### Gateway address

Find the shared Istio Gateway IP in the deployment summary or watch for it with kubectl.

```bash
kubectl -n exercises get gateways.gateway.networking.k8s.io log-output-ping-pong-ingress --watch
```

The app should be available at `http://<GATEWAY_ADDRESS>/pingpong` once the IP address is assigned.
