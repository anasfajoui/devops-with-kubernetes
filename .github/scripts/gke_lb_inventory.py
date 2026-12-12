"""Identify the Compute Engine resources created for this GKE cluster's load balancers."""

import hashlib
import json
import re
import shutil
import string
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime


COMPUTE_COMMANDS = {
    "addresses": "addresses",
    "forwardingRules": "forwarding-rules",
    "targetHttpProxies": "target-http-proxies",
    "targetHttpsProxies": "target-https-proxies",
    "targetGrpcProxies": "target-grpc-proxies",
    "targetPools": "target-pools",
    "urlMaps": "url-maps",
    "backendServices": "backend-services",
    "healthChecks": "health-checks",
    "httpHealthChecks": "http-health-checks",
    "httpsHealthChecks": "https-health-checks",
    "networkEndpointGroups": "network-endpoint-groups",
    "firewalls": "firewall-rules",
}

_FIELDS = {
    "addresses": "address,users",
    "forwardingRules": "target,backendService,IPAddress",
    "targetHttpProxies": "urlMap",
    "targetHttpsProxies": "urlMap",
    "targetGrpcProxies": "urlMap",
    "targetPools": "healthChecks,backupPool",
    "urlMaps": "defaultService,defaultRouteAction,pathMatchers",
    "backendServices": "backends,healthChecks,usedBy,loadBalancingScheme",
    "firewalls": "targetTags",
}
_RESOURCE = re.compile(r"(?:^|/)((?:global|(?:regions|zones)/[^/]+)/[^/]+/[^/]+)$")
_GATEWAY = re.compile(r"^(gkegw1-[a-z0-9]+-)")
_NEG = re.compile(r"^k8s1-([0-9a-f]{8})-")
_NODE_CHECK = re.compile(r"^k8s-([0-9a-f]{16})-node$")
_INGRESS_FIREWALL = re.compile(r"^k8s-fw-l7--([0-9a-f]{16})$")
_CLASSIC_CHECK = r"(?:k8s1-[0-9a-f]{8}-|k8s-be-|k8s2-[a-z0-9]{8}-|k8s-[a-z0-9]+-node)"
_FRONTEND = r"(?:k8s2-(?:fr|fs|tcp|udp)-|k8s-(?:fw|fws)-|a[0-9a-f]{31}$)"
# A bare name in an Ingress annotation has neither type nor location. Keep resource
# type checks even for an exact URI hint, e.g. a user-provided health check.
_K8S_NAMES = {
    "forwardingRules": _FRONTEND, "addresses": _FRONTEND,
    "targetHttpProxies": r"k8s2-tp-|k8s-tp-",
    "targetHttpsProxies": r"k8s2-ts-|k8s-tps-",
    "urlMaps": r"k8s2-(?:um|rm)-|k8s-(?:um|rm)-",
    "backendServices": _CLASSIC_CHECK,
    "healthChecks": _CLASSIC_CHECK, "httpHealthChecks": _CLASSIC_CHECK,
    "httpsHealthChecks": _CLASSIC_CHECK, "targetPools": r"a[0-9a-f]{31}$",
    "firewalls": r"k8s-fw-|k8s-[0-9a-f]+-node-|k8s2-[a-z0-9]{8}-",
    "networkEndpointGroups": r"k8s1-[0-9a-f]{8}-|k8s2-[a-z0-9]{8}-",
}


def resource_key(link):
    """Keep scope and location, so identically named zonal resources remain distinct."""
    match = _RESOURCE.search(link or "")
    return match.group(1) if match else None


def cloud_inventory(project):
    def read(collection):
        fields = "id,name,selfLink,description,creationTimestamp"
        if collection in _FIELDS:
            fields += "," + _FIELDS[collection]
        command = [shutil.which("gcloud") or "gcloud", "compute", COMPUTE_COMMANDS[collection],
                   "list", "--project", project, f"--format=json({fields})", "--quiet"]
        output = subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True).stdout
        result = {}
        for item in json.loads(output):
            key = resource_key(item["selfLink"])
            if not key or key.split("/")[-2:] != [collection, item["name"]]:
                raise ValueError(f"Unexpected {collection} selfLink: {item['selfLink']}")
            result[key] = item
        return result

    with ThreadPoolExecutor(max_workers=4) as pool:
        return {key: item for entries in pool.map(read, COMPUTE_COMMANDS)
                for key, item in entries.items()}


def _description(item):
    try:
        owner = json.loads(item.get("description") or "{}")
        return owner if isinstance(owner, dict) else {}
    except (ValueError, TypeError):
        return {}


def _time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _generated(collection, name):
    if _GATEWAY.match(name):
        return collection not in {"targetPools", "httpHealthChecks", "httpsHealthChecks", "networkEndpointGroups"}
    return bool(collection in _K8S_NAMES and re.match(_K8S_NAMES[collection], name))


def _v2_name(name, uid_hash):
    # ingress-gce's V2 Ingress and L4 namers embed ContentHash(kubeSystemUID, 8).
    return bool(re.match(rf"^k8s2-(?:(?:fr|fs|tp|ts|um|rm|tcp|udp)-)?{uid_hash}-", name))


def owned_resources(inventory, hints, cluster_path, created, namespace_uid):
    """Return the remaining resources and JSON-serializable evidence for a retry.

    Only verified resources go in 'keys'. Unknown Gateway generations are reported
    as pending when no generation has been identified, but cannot be force-cleaned.
    """
    if not namespace_uid or not cluster_path:
        raise ValueError("Missing GKE cluster identity")
    alphabet = string.digits + string.ascii_lowercase
    uid_hash = "".join(alphabet[b % len(alphabet)] for b in hashlib.sha256(namespace_uid.encode()).digest()[:8])
    started = _time(created)
    candidates = {key: item for key, item in inventory.items()
                  if _time(item["creationTimestamp"]) >= started}
    owners = {key: _description(item) for key, item in candidates.items()}
    names = set(hints.get("names", []))
    known = set(hints.get("keys", []))
    # Kubernetes annotations may include full Compute URLs. Resolve only those for
    # this project (GKE uses both project IDs and project numbers).
    projects = {cluster_path.split("/")[2]}
    for item in inventory.values():
        if match := re.search(r"/projects/([^/]+)/", item.get("selfLink", "")):
            projects.add(match[1])
    for ref in hints.get("project_refs", []):
        project_ref = re.search(r"(?:^|/)projects/([^/]+)/", ref)
        if project_ref and project_ref[1] in projects and resource_key(ref):
            known.add(resource_key(ref))
    keys = {key for key in known if resource_key(key) == key and _generated(*key.split("/")[-2:])}
    annotated = set(hints.get("typed_names", []))
    duplicates = set()
    seen = set()
    for key in candidates:
        kind_and_name = "/".join(key.split("/")[-2:])
        if kind_and_name in seen:
            duplicates.add(kind_and_name)
        seen.add(kind_and_name)
    service_lbs = {("a" + uid.replace("-", ""))[:32] for uid in hints.get("service_uids", [])}
    generations = set(hints.get("gateway_generations", []))
    ingress_ids = set(hints.get("ingress_ids", []))
    short_ids = set(hints.get("neg_cluster_ids", []))
    addresses = set(hints.get("shared_addresses", []))
    node_tags = set(hints.get("node_tags", []))
    foreign = set()

    def remember_name(name):
        generation = _GATEWAY.match(name)
        if generation:
            generations.add(generation[1])
        neg = _NEG.match(name)
        if neg:
            short_ids.add(neg[1])
        node_check = _NODE_CHECK.fullmatch(name)
        if node_check:
            ingress_ids.add(node_check[1])

    for name in names | {key.rsplit("/", 1)[-1] for key in keys | annotated}:
        # The Ingress/NEG cluster UID comes from cloud ownership evidence below.
        if generation := _GATEWAY.match(name):
            generations.add(generation[1])

    for key, item in inventory.items():
        collection, name = key.split("/")[-2:]
        owner = owners[key] if key in candidates else _description(item)
        gateway = re.fullmatch(r"/namespaces/[^/]+/gateways/[^/]+", owner.get("k8sResource", ""))
        if gateway and owner.get("k8sCluster") not in (None, "", cluster_path) and _GATEWAY.match(name):
            foreign.add(_GATEWAY.match(name)[1])
        if key not in candidates:
            continue
        if gateway and owner.get("k8sCluster") == cluster_path and _generated(collection, name):
            keys.add(key)
            remember_name(name)
        if collection == "networkEndpointGroups" and owner.get("cluster-uid") == namespace_uid:
            keys.add(key)
            remember_name(name)
        if collection == "targetPools" and name in service_lbs:
            # A target-pool Service uses a cluster-wide, legacy HTTP health check.
            for link in item.get("healthChecks", []):
                check = resource_key(link)
                if check in candidates and _NODE_CHECK.fullmatch(candidates[check]["name"]):
                    remember_name(candidates[check]["name"])
        targets = set(item.get("targetTags", []))
        if collection == "firewalls" and targets and targets <= node_tags:
            match = _INGRESS_FIREWALL.fullmatch(name)
            if match:
                ingress_ids.add(match[1])
            cluster_id = owner.get("kubernetes.io/cluster-id", "")
            if re.fullmatch(r"[0-9a-f]{16}", cluster_id) and name == f"k8s-{cluster_id}-node-http-hc":
                ingress_ids.add(cluster_id)

    short_ids.update(value[:8] for value in ingress_ids)
    shared_health = {f"k8s-{value}-node" for value in ingress_ids}
    neg_names = set(hints.get("neg_names", []))
    firewall_names = {f"k8s-fw-l7--{value}" for value in ingress_ids}
    firewall_names.update(f"{value}-http-hc" for value in shared_health)
    for lb in service_lbs:
        firewall_names.update((f"k8s-fw-{lb}", f"k8s-fw-{lb}-deny", f"k8s-{lb}-http-hc"))

    pending = set()
    for key, item in candidates.items():
        collection, name = key.split("/")[-2:]
        if collection == "addresses" and (name in addresses or item.get("address") in addresses
                                          or key in addresses):
            keys.discard(key)
            continue
        owner = owners[key]
        if owner.get("k8sCluster") not in (None, "", cluster_path):
            keys.discard(key)
            continue
        if collection == "networkEndpointGroups" and owner.get("cluster-uid") not in (None, "", namespace_uid):
            keys.discard(key)
            continue
        generation = _GATEWAY.match(name)
        # Never claim a user-reserved address solely because its name looks generated.
        if collection == "addresses":
            matched = key in keys
        elif collection == "networkEndpointGroups":
            zone_and_name = f"{key.split('/')[1]}/{name}"
            matched = owner.get("cluster-uid") == namespace_uid or (
                _generated(collection, name) and (key in keys or zone_and_name in neg_names or _v2_name(name, uid_hash))
            )
        else:
            kind_and_name = f"{collection}/{name}"
            trusted_annotation = (kind_and_name in annotated and kind_and_name not in duplicates
                                  and _generated(collection, name))
            owned_generation = generation and generation[1] in generations and generation[1] not in foreign
            matched = key in keys or trusted_annotation or (
                _generated(collection, name) and bool(_v2_name(name, uid_hash) or owned_generation)
            )
            if collection in {"backendServices", "healthChecks"}:
                neg = _NEG.match(name)
                matched |= bool(neg and neg[1] in short_ids)
            if collection in {"forwardingRules", "targetPools"}:
                matched |= name in service_lbs
            elif collection in {"httpHealthChecks", "healthChecks"}:
                matched |= name in shared_health
            elif collection == "firewalls":
                matched |= name in firewall_names
        if matched:
            pending.add(key)
            if collection == "firewalls" and node_tags and set(item.get("targetTags", [])) - node_tags:
                # A rule now targets nodes outside the verified cluster.
                keys.discard(key)
            else:
                keys.add(key)
        elif generation and not generations and generation[1] not in foreign:
            pending.add(key)

    # An automatically reserved Ingress address can be named after its matching
    # forwarding rule. An explicit named/static IP remains user-owned.
    for key in list(pending):
        scope, collection, name = key.rsplit("/", 2)
        if key not in keys or collection != "forwardingRules":
            continue
        address_key = f"{scope}/addresses/{name}"
        address = candidates.get(address_key)
        if (address and _generated("addresses", name) and name not in addresses
                and address_key not in addresses and address.get("address") not in addresses
                and address.get("address") and address["address"] == candidates[key].get("IPAddress")):
            keys.add(address_key)
            pending.add(address_key)

    updated = dict(hints, keys=sorted(keys), gateway_generations=sorted(generations),
                   ingress_ids=sorted(ingress_ids), neg_cluster_ids=sorted(short_ids))
    return pending, updated
