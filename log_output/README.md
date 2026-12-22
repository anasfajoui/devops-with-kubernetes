## Log Output

- The reader fetches the counter from `http://ping-pong.exercises.svc.cluster.local/pings` on the [Ping Pong Knative Service](../ping_pong/).
- The writer and reader containers only share their generated log through an `emptyDir` volume inside the Log Output pod.
- The `log-output-config` ConfigMap provides `/config/information.txt` as a mounted file and `MESSAGE` as an environment variable.

### Endpoints

- `GET /` returns the configured file and environment values, latest timestamped log output, and pong count fetched from the Ping Pong application.
- `GET /readyz` checks the local log and configuration files. The probe leaves Ping Pong idle so it can scale to zero.

### Deployment

On a push to `main`, the [release workflow](../.github/workflows/main.yml) builds the Log Output, Ping Pong and Greeter images, pushes them to the registry, and commits their tags. It provisions the Ping Pong database Secret from SOPS and applies the shared `ping-pong` Argo CD Application.

To view the Application, open the Argo CD HTTPS address in the workflow summary and select **ping-pong** after signing in. For the first sign-in, use `admin` and retrieve the initial password with your kubectl context set to the GKE cluster.

```sh
kubectl -n argocd get secret argocd-initial-admin-secret -o go-template='{{.data.password | base64decode}}'
```

### Gateway address

Istio manages the shared Gateway for Log Output and Ping Pong. The release workflow reports its public IP in the deployment summary. You can also watch for it with kubectl.

```bash
kubectl -n exercises get gateways.gateway.networking.k8s.io log-output-ping-pong-ingress --watch
```

The Gateway routes `/` to `log-output-svc` and `/pingpong` to Ping Pong through Kourier.
