## Ping Pong

### Endpoints

- `GET /` increments the PostgreSQL-backed counter and returns `pong <count>`.
- `GET /pings` returns the current count for the Log Output application.
- `GET /readyz` returns `200` when a fresh PostgreSQL `SELECT 1` succeeds, or `503` when the database cannot be reached or the query fails.

### 5.7. Deploy to serverless

- The [release workflow](../.github/workflows/main.yml) installs Knative Serving and Kourier on GKE. Argo CD syncs the [Knative Service](manifests/service.yaml) to the `exercises` namespace.
- [Log Output](../log_output/) calls `http://ping-pong.exercises.svc.cluster.local/pings`.
- The Istio [HTTPRoute](manifests/route.yaml) rewrites `/pingpong` to `/` and sets the same hostname before forwarding the request to `kourier-internal`. A [ReferenceGrant](../knative/manifests/reference-grant.yaml) allows the route to use that Service in `kourier-system`.
- When Ping Pong scales to zero, PostgreSQL keeps the counter. The next request starts a new Ping Pong pod.

### Gateway address

Find the shared Istio Gateway IP in the deployment summary or watch for it with kubectl.

```bash
kubectl -n exercises get gateways.gateway.networking.k8s.io log-output-ping-pong-ingress --watch
```

The app should be available at `http://<GATEWAY_ADDRESS>/pingpong` once the IP address is assigned.

To watch Ping Pong scale down, stop sending requests to both apps. Once the pod is gone, open `/pingpong` again and check that the count increases.

```sh
kubectl -n exercises get pods --selector serving.knative.dev/service=ping-pong --watch
```
