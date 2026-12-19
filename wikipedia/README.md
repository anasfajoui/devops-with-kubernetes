# Wikipedia with init and sidecar

The [Deployment](manifests/deployment.yaml) runs one init container, one sidecar, and one main container in one Pod. They share an `emptyDir` volume.

## Access on GKE

The [release workflow](../.github/workflows/main.yml) deploys Wikipedia in its own `wikipedia` namespace on exercise runs from `main`. The Service is internal to the cluster. With kubectl connected to GKE, run the command from the deployment summary in a local terminal.

```sh
kubectl -n wikipedia port-forward service/wikipedia-svc 8080:80
```

Keep the terminal open and visit [localhost:8080](http://localhost:8080/).
