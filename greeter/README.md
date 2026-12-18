# Greeter

[Log Output](../log_output/) sends a `GET /` request to `http://greeter-svc:80/` and displays the greeting alongside the log entry and Ping Pong count.

## Greeter v1

The [release workflow](../.github/workflows/main.yml) enables Istio ambient mode and deploys a waypoint in the `exercises` namespace. The [ClusterIP Service](manifests/service.yaml) forwards requests from port `80` to port `8080` on the [Greeter v1 pod](manifests/deployment.yaml).

With only v1 deployed, Log Output always shows the same greeting.

```text
Greetings: Hello from version 1
```

The Kiali graph shows Log Output (`outputlogger`) calling `greeter-svc`, with all Greeter traffic going to v1.

## Traffic split between v1 and v2

Both Deployments use the same image. Each sets `GREETER_VERSION` to identify its version in the greeting.

Log Output calls `greeter-svc`. The [HTTPRoute](manifests/route.yaml) attaches to that Service and tells the Istio waypoint how to distribute requests.

- `greeter-svc-1`: 75%
- `greeter-svc-2`: 25%

![Kiali showing Log Output sending requests to both Greeter v1 and v2 in the exercises namespace](screenshots/kiali-greeter-traffic-split.png)
