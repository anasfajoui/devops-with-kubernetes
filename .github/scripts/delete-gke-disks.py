"""Remove detached PVC disks after the course cluster has been deleted."""

import base64
import json
import os
import re
import subprocess


TODO_CLAIMS = {"todo-postgres-data-todo-postgres-0", "shared-storage-claim"}
CLAIMS = {
    "exercises": {"postgres-data-postgres-0"},
    "monitoring": {"prom-prometheus-server", "storage-loki-0"},
    "project": TODO_CLAIMS,
    "staging": TODO_CLAIMS,
    "production": TODO_CLAIMS,
}

# These older disks lack cluster-name labels. The cluster IDs were verified
# against dwk-cluster node creation audit logs in europe-west1-b (Oct–Nov 2026).
LEGACY_CLUSTER_IDS = {
    "3s67p6ecgbatngawyz4xw3yalvv4tfqvrvpum24q4zqfffxvzg6q",
    "4w3rpvhsunbxredzmtilu3r3lkurnwsl5nbewee3m7tddm6ioxgq",
    "6e56ybivubckhosg3k47zykb2ns47dm3uqqeqmfurnjmh2cfq4za",
    "gxx3usvhtbfkje6u64f7gdlkvjpgogbn5mxexdncdl7tob6pplcq",
    "iafzfa4smnbxbhr6xzroogmv3ugfb3jcw6yuwzfnh2bnwv46azra",
    "j6t4kjqdifgibd4q65wtyms76lh466jwgkvua65ikflvsikzgbra",
    "wxhbgdtdjrdd3ltc4chhmbkhm676mxdmrrqeqw4f6w2ve3fnzboq",
}


def eligible(disk, zone, cluster, known_ids):
    name = disk["name"]
    if not re.fullmatch(r"pvc-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", name):
        return False
    if disk.get("users") or disk.get("status") != "READY" or disk.get("zone", "").split("/")[-1] != zone:
        return False

    labels = disk.get("labels") or {}
    owner = labels.get("cluster-id-gke-io")
    if not owner or labels.get("goog-gke-cluster-id-base32", owner) != owner:
        return False
    if labels.get("reclaim-policy-gke-io", "delete") != "delete":
        return False
    owner_name = labels.get("goog-k8s-cluster-name")
    owner_zone = labels.get("goog-k8s-cluster-location")
    if owner_name not in (None, cluster) or owner_zone not in (None, zone):
        return False
    if owner not in known_ids and (owner_name, owner_zone) != (cluster, zone):
        return False

    try:
        volume = json.loads(disk.get("description") or "{}")
    except json.JSONDecodeError:
        return False
    if not isinstance(volume, dict):
        return False
    namespace = volume.get("kubernetes.io/created-for/pvc/namespace")
    claim = volume.get("kubernetes.io/created-for/pvc/name")
    return (
        volume.get("storage.gke.io/created-by") == "pd.csi.storage.gke.io"
        and volume.get("kubernetes.io/created-for/pv/name") == name
        and isinstance(namespace, str) and isinstance(claim, str)
        and claim in CLAIMS.get(namespace, ())
    )


def cleanup(project, zone, cluster, cluster_id):
    # A running cluster can have temporarily detached volumes, including databases.
    active = json.loads(subprocess.check_output([
        "gcloud", "container", "clusters", "list", "--project", project, "--zone", zone, "--format=json(name)",
    ]))
    if any(item["name"] == cluster for item in active):
        raise SystemExit(f"Refusing to delete disks while {cluster} exists in {zone}.")

    known_ids = set()
    if (cluster, zone) == ("dwk-cluster", "europe-west1-b"):
        known_ids.update(LEGACY_CLUSTER_IDS)
    if cluster_id:
        # GKE returns a hex ID but stores it in base32 on disk labels.
        known_ids.add(base64.b32encode(bytes.fromhex(cluster_id)).decode().lower().rstrip("="))

    def inventory():
        disks = json.loads(subprocess.check_output([
            "gcloud", "compute", "disks", "list", "--project", project, "--zones", zone,
            "--format=json(name,id,zone,status,users,description,labels,sizeGb)",
        ]))
        return {d["name"]: d for d in disks if eligible(d, zone, cluster, known_ids)}

    candidates = inventory()
    names = sorted(candidates)
    print(f"Found {len(names)} detached PVC disks for {cluster} in {zone}.")
    for start in range(0, len(names), 25):
        # Recheck attachment, ownership and immutable disk IDs before each batch.
        current = inventory()
        batch = [name for name in names[start:start + 25]
                 if name in current and current[name]["id"] == candidates[name]["id"]]
        if not batch:
            continue
        size = sum(int(current[name]["sizeGb"]) for name in batch)
        print(f"Deleting {len(batch)} disks ({size} GB): {', '.join(batch)}")
        subprocess.run([
            "gcloud", "compute", "disks", "delete", *batch, "--project", project, "--zone", zone, "--quiet",
        ], check=True)


if __name__ == "__main__":
    cleanup(os.environ["PROJECT_ID"], os.environ["GKE_LOCATION"], os.environ["GKE_CLUSTER"],
            os.environ.get("GKE_CLUSTER_ID"))
