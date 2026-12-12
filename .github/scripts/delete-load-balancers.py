"""Release this cluster's Kubernetes load balancers before deleting the GKE cluster."""

import json
import os
import shutil
import subprocess
import sys
import time
from collections import defaultdict

from gke_lb_inventory import COMPUTE_COMMANDS, cloud_inventory, owned_resources, resource_key
from gke_lb_kubernetes import delete_owners, kubectl, pending_owners, snapshot, stop_argocd


CHECKPOINT = "gateway-teardown-inventory"
CONTROLLER_GRACE = 180
TIMEOUT = 1800
POLL_INTERVAL = 15
DELETE_ORDER = (
    "forwardingRules", "targetHttpProxies", "targetHttpsProxies", "targetGrpcProxies",
    "urlMaps", "backendServices", "targetPools", "healthChecks", "httpHealthChecks",
    "httpsHealthChecks", "networkEndpointGroups", "addresses", "firewalls",
)


def gcloud(*args, **kwargs):
    return subprocess.run([shutil.which("gcloud") or "gcloud", *args], text=True, **kwargs)


def load_checkpoint(uid):
    result = kubectl("-n", "kube-system", "get", "configmap", CHECKPOINT, "--ignore-not-found", "-o", "json")
    data = json.loads(result).get("data", {}) if result else {}
    if "inventory.json" in data:
        checkpoint = json.loads(data["inventory.json"])
        if checkpoint["namespace_uid"] != uid:
            raise RuntimeError("Saved inventory belongs to a different cluster.")
        return checkpoint
    return {"namespace_uid": uid, "hints": {"names": data.get("resourceNames", "").splitlines()}, "ids": {}}


def save_checkpoint(state):
    kubectl("apply", "-f", "-", document={
        "apiVersion": "v1", "kind": "ConfigMap",
        "metadata": {"namespace": "kube-system", "name": CHECKPOINT},
        "data": {"inventory.json": json.dumps(state, sort_keys=True, separators=(",", ":"))},
    })


def links(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from links(child)
    elif isinstance(value, list):
        for child in value:
            yield from links(child)
    elif isinstance(value, str) and (key := resource_key(value)):
        yield key


def release_leftovers(project, inventory, pending, checkpoint):
    # A URL map, backend, or pool can still have a consumer outside this cluster.
    # Only remove leaves of the dependency graph, starting with the frontends.
    in_use = set()
    for key, item in inventory.items():
        if item.get("users") or item.get("usedBy"):
            in_use.add(key)
        for field in ("target", "urlMap", "backendService", "defaultService", "defaultRouteAction",
                      "pathMatchers", "backends", "healthChecks", "backupPool"):
            in_use.update(links(item.get(field)))

    verified = set(checkpoint["hints"]["keys"]) & pending
    for collection in DELETE_ORDER:
        # Firewall rules have no Compute reference to the traffic they allow.
        if collection == "firewalls" and any("/firewalls/" not in key for key in pending):
            return
        by_scope = defaultdict(list)
        for key in sorted(verified - in_use):
            scope, kind, name = key.rsplit("/", 2)
            if kind == collection and checkpoint["ids"].get(key) == inventory[key]["id"]:
                by_scope[scope].append(name)
        if not by_scope:
            continue
        for scope, names in by_scope.items():
            flags = []
            if scope.startswith("regions/"):
                flags = ["--region", scope.split("/")[1]]
            elif scope.startswith("zones/"):
                flags = ["--zone", scope.split("/")[1]]
            elif scope == "global" and collection in {
                "addresses", "forwardingRules", "targetHttpProxies", "targetHttpsProxies",
                "urlMaps", "backendServices", "healthChecks",
            }:
                flags = ["--global"]
            # gcloud accepts one NEG per delete command. Other collections accept a batch.
            batches = [[name] for name in names] if collection == "networkEndpointGroups" else [names]
            for batch in batches:
                print(f"Releasing {scope}/{collection}: {', '.join(batch)}", flush=True)
                result = gcloud("compute", COMPUTE_COMMANDS[collection], "delete", *batch,
                                *flags, "--project", project, "--quiet", capture_output=True)
                if result.returncode:
                    # The controller may finish first or a detach operation may still be running.
                    error = result.stderr.lower()
                    if not any(message in error for message in ("was not found", "resourceinusebyanotherresource",
                                                                 "is already being used by")):
                        raise RuntimeError(result.stderr.strip() or f"Could not release {scope}/{collection}")
                    print(result.stderr.strip(), flush=True)
        return  # Re-read all references before releasing the next layer.


def teardown(project, location, cluster):
    project_number = gcloud("projects", "describe", project, "--format=value(projectNumber)",
                            check=True, stdout=subprocess.PIPE).stdout.strip()
    cluster_info = json.loads(gcloud(
        "container", "clusters", "describe", cluster, "--project", project, "--location", location,
        "--format=json(createTime,id)", check=True, stdout=subprocess.PIPE,
    ).stdout)
    if not project_number.isdigit() or not cluster_info["createTime"]:
        raise RuntimeError("Could not identify the GKE cluster.")
    cluster_path = f"/projects/{project_number}/locations/{location}/clusters/{cluster}"
    stop_argocd()
    captured = snapshot()
    uid = captured["namespace_uid"]
    # GKE's shared Ingress firewall targets the node tag of this cluster incarnation.
    captured["node_tags"] = [f"gke-{cluster}-{cluster_info['id'][:8]}-node"]
    checkpoint = load_checkpoint(uid)
    saved = json.dumps(checkpoint, sort_keys=True)
    for field, values in captured.items():
        if field not in ("namespace_uid", "owners"):
            checkpoint["hints"][field] = sorted(set(checkpoint["hints"].get(field, [])) | set(values))

    deadline = time.monotonic() + TIMEOUT
    fallback_at = None
    empty_once = False
    while time.monotonic() < deadline:
        inventory = cloud_inventory(project)
        pending, hints = owned_resources(inventory, checkpoint["hints"], cluster_path,
                                         cluster_info["createTime"], uid)
        checkpoint["hints"] = hints
        for key in pending.intersection(hints["keys"]):
            checkpoint["ids"].setdefault(key, inventory[key]["id"])
        serialized = json.dumps(checkpoint, sort_keys=True)
        if serialized != saved:
            save_checkpoint(checkpoint)
            saved = serialized
        if fallback_at is None:
            # Save the evidence before Kubernetes removes its annotations and owner UIDs.
            delete_owners(captured)
            fallback_at = time.monotonic() + CONTROLLER_GRACE
        owners = pending_owners(captured)
        if not owners and not pending:
            if empty_once:
                if snapshot()["owners"]:
                    raise RuntimeError("New load-balancer owners appeared during teardown. Retry before deleting the cluster.")
                print("Kubernetes owners and their Compute load-balancer resources have been removed.")
                return
            empty_once = True
        else:
            empty_once = False
            print("Waiting for:\n  " + "\n  ".join([*owners, *sorted(pending)]), flush=True)
            if time.monotonic() >= fallback_at:
                release_leftovers(project, inventory, pending, checkpoint)
        time.sleep(POLL_INTERVAL)
    raise RuntimeError(f"Load-balancer cleanup timed out. Keeping {cluster} running; rerun teardown to resume.")


if __name__ == "__main__":
    try:
        teardown(os.environ["PROJECT_ID"], os.environ["GKE_LOCATION"], os.environ["GKE_CLUSTER"])
    except (RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
