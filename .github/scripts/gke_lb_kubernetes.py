"""Find the Kubernetes owners of GKE load balancers before asking controllers to remove them."""

import json
import re
import subprocess


GATEWAY = "gateways.gateway.networking.k8s.io"
ROUTE = "httproutes.gateway.networking.k8s.io"


def kubectl(*args, document=None):
    return subprocess.run(
        ["kubectl", *args], input=json.dumps(document) if document is not None else None,
        text=True, stdout=subprocess.PIPE, check=True,
    ).stdout.strip()


def stop_argocd():
    controller = kubectl("-n", "argocd", "get", "statefulset", "argocd-application-controller",
                         "--ignore-not-found", "-o", "name")
    if controller:
        kubectl("-n", "argocd", "scale", controller, "--replicas=0")
        kubectl("-n", "argocd", "wait", "--for=delete", "pod", "-l",
                "app.kubernetes.io/name=argocd-application-controller", "--timeout=5m")


def items(resource):
    return json.loads(kubectl("get", resource, "-A", "-o", "json"))["items"]


def identity(obj):
    metadata = obj["metadata"]
    return metadata["namespace"] + "/" + metadata["name"]


def snapshot():
    hints = {field: set() for field in (
        "names", "typed_names", "keys", "project_refs", "gateway_paths", "ingress_names", "service_names",
        "service_uids", "neg_names", "shared_addresses",
    )}
    owners = []

    def track(obj):
        owners.append({
            "apiVersion": obj["apiVersion"], "kind": obj["kind"],
            "metadata": {key: obj["metadata"][key] for key in ("name", "namespace", "uid")},
        })

    def cloud_name(collection, name):
        hints["names"].add(name)
        hints["typed_names"].add(f"{collection}/{name}")

    crds = kubectl("get", "crd", GATEWAY, ROUTE, "--ignore-not-found", "-o", "name")
    installed = {line.rsplit("/", 1)[-1] for line in crds.splitlines()}
    gateways = set()
    for gateway in items(GATEWAY) if GATEWAY in installed else []:
        gateway_class = gateway["spec"]["gatewayClassName"]
        # Istio recreates its LoadBalancer Service while the ingress Gateway exists.
        if gateway_class == "istio" and gateway["metadata"]["name"] == "log-output-ping-pong-ingress":
            track(gateway)
            continue
        if not gateway_class.startswith("gke-l7-"):
            continue
        track(gateway)
        namespace, name = identity(gateway).split("/")
        gateways.add((namespace, name))
        hints["gateway_paths"].add(f"/namespaces/{namespace}/gateways/{name}")
        for address in gateway["spec"].get("addresses", []):
            hints["shared_addresses"].add(address["value"])
        annotations = gateway["metadata"].get("annotations", {})
        for kind in ("addresses", "forwarding-rules", "target-http-proxies", "target-https-proxies",
                     "url-maps", "backend-services", "health-checks", "firewalls"):
            for ref in annotations.get("networking.gke.io/" + kind, "").split(","):
                ref = ref.strip()
                match = re.search(r"(?:^|/)((?:projects/[^/]+/)?(?:global|regions/[^/]+|zones/[^/]+)/[^/]+/[^/]+)$", ref)
                if match:
                    field = "project_refs" if match[1].startswith("projects/") else "keys"
                    hints[field].add(match[1])
                elif ref.startswith("gkegw1-"):
                    hints["names"].add(ref)

    service_refs = set()
    for route in items(ROUTE) if ROUTE in installed else []:
        namespace = route["metadata"]["namespace"]
        parents = route["spec"].get("parentRefs", [])
        matches = [
            ref.get("group", "gateway.networking.k8s.io") == "gateway.networking.k8s.io"
            and ref.get("kind", "Gateway") == "Gateway"
            and (ref.get("namespace", namespace), ref["name"]) in gateways for ref in parents
        ]
        if any(matches):
            if all(matches):
                track(route)
            for rule in route["spec"].get("rules", []):
                for ref in rule.get("backendRefs", []):
                    if ref.get("group", "") == "" and ref.get("kind", "Service") == "Service":
                        service_refs.add((ref.get("namespace", namespace), ref["name"]))

    for ingress in items("ingresses.networking.k8s.io"):
        meta, spec = ingress["metadata"], ingress["spec"]
        annotations = meta.get("annotations", {})
        ingress_class = annotations.get("kubernetes.io/ingress.class", "")
        if ingress_class not in ("gce", "gce-internal", "gce-regional-external"):
            if ingress_class or spec.get("ingressClassName"):
                continue
        track(ingress)
        hints["ingress_names"].add(identity(ingress))
        for key in ("global-static-ip-name", "regional-static-ip-name"):
            if name := annotations.get("kubernetes.io/ingress." + key):
                hints["shared_addresses"].add(name)
        for key, collection in {
            "forwarding-rule": "forwardingRules", "https-forwarding-rule": "forwardingRules",
            "target-proxy": "targetHttpProxies", "https-target-proxy": "targetHttpsProxies",
            "url-map": "urlMaps", "redirect-url-map": "urlMaps", "static-ip": "addresses",
        }.items():
            if name := annotations.get("ingress.kubernetes.io/" + key):
                cloud_name(collection, name)
        for name in json.loads(annotations.get("ingress.kubernetes.io/backends", "{}")):
            cloud_name("backendServices", name)
        backends = [spec.get("defaultBackend", {})]
        for rule in spec.get("rules", []):
            backends.extend(path["backend"] for path in rule.get("http", {}).get("paths", []))
        service_refs.update((meta["namespace"], backend["service"]["name"])
                            for backend in backends if "service" in backend)

    for service in items("services"):
        meta, spec = service["metadata"], service["spec"]
        namespace, name = meta["namespace"], meta["name"]
        annotations = meta.get("annotations", {})
        neg = json.loads(annotations.get("cloud.google.com/neg-status", "{}"))
        neg_names = neg.get("network_endpoint_groups", {}).values()
        for zone in neg.get("zones", []):
            hints["neg_names"].update(f"{zone}/{group}" for group in neg_names)
        lb_class = spec.get("loadBalancerClass") or ""
        is_lb = spec.get("type") == "LoadBalancer" and (not lb_class or lb_class.startswith("networking.gke.io/"))
        standalone = json.loads(annotations.get("cloud.google.com/neg", "{}")).get("exposed_ports")
        if not (is_lb or standalone or neg_names or (namespace, name) in service_refs):
            continue
        hints["service_names"].add(identity(service))
        if is_lb:
            hints["service_uids"].add(meta["uid"])
            if ip := spec.get("loadBalancerIP"):
                hints["shared_addresses"].add(ip)
            hints["shared_addresses"].update(value.strip() for value in
                annotations.get("networking.gke.io/load-balancer-ip-addresses", "").split(",") if value.strip())
            for key, collection in {
                "backend-service": "backendServices", "healthcheck": "healthChecks",
                "tcp-forwarding-rule": "forwardingRules", "udp-forwarding-rule": "forwardingRules",
                "firewall-rule": "firewalls", "firewall-rule-for-hc": "firewalls",
            }.items():
                if name_hint := annotations.get("service.kubernetes.io/" + key):
                    cloud_name(collection, name_hint)
        # Removing Ingresses releases their use of the GKE-managed default backend Service.
        # Keep the add-on controllers and Kubernetes API Service available during cleanup.
        if (meta.get("labels", {}).get("addonmanager.kubernetes.io/mode") in ("Reconcile", "EnsureExists")
                or (namespace, name) in {("kube-system", "default-http-backend"), ("default", "kubernetes")}):
            continue
        track(service)

    namespace_uid = json.loads(kubectl("get", "namespace", "kube-system", "-o", "json"))["metadata"]["uid"]
    return {**{key: sorted(values) for key, values in hints.items()}, "namespace_uid": namespace_uid,
            "owners": owners}


def manifest_list(owners):
    return {"apiVersion": "v1", "kind": "List", "items": owners}


def delete_owners(captured):
    # UID preconditions protect a same-name replacement. A normal DELETE keeps finalizers.
    resources = {"HTTPRoute": "httproutes", "Gateway": "gateways", "Ingress": "ingresses", "Service": "services"}
    for kind, plural in resources.items():
        for obj in captured["owners"]:
            if obj["kind"] != kind:
                continue
            meta, version = obj["metadata"], obj["apiVersion"]
            api = f"apis/{version}" if "/" in version else f"api/{version}"
            path = f"/{api}/namespaces/{meta['namespace']}/{plural}/{meta['name']}"
            print(f"Deleting {kind} {identity(obj)}", flush=True)
            try:
                kubectl("delete", "--raw", path, "-f", "-", document={
                    "apiVersion": "v1", "kind": "DeleteOptions", "preconditions": {"uid": meta["uid"]},
                })
            except subprocess.CalledProcessError:
                # Another controller may already have removed the object.
                if kubectl("get", "-f", "-", "--ignore-not-found", "-o", "name", document=obj):
                    raise


def pending_owners(captured):
    targets = captured["owners"]
    if not targets:
        return []
    by_name = {(obj["kind"], identity(obj)): obj["metadata"]["uid"] for obj in targets}
    result = kubectl("get", "-f", "-", "--ignore-not-found", "-o", "json",
                     document=manifest_list(targets))
    response = json.loads(result) if result else {"items": []}
    pending = []
    for obj in response.get("items", [response]):
        key = (obj["kind"], identity(obj))
        label = "/".join(key)
        if obj["metadata"]["uid"] != by_name[key] or not obj["metadata"].get("deletionTimestamp"):
            raise RuntimeError(f"{label} was recreated or is no longer deleting")
        pending.append(label)
    return pending
