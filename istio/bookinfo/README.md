# Bookinfo on Istio ambient mesh

## 1. Deploy the sample application

```sh
devops-with-kubernetes> kubectl get pods -n default
NAME                                      READY   STATUS    RESTARTS   AGE
details-v1-6b47c8674f-qg25g               1/1     Running   0          8d
productpage-v1-5d9d7d6c86-nknq5           1/1     Running   0          8d
ratings-v1-554f9d5d57-zx267               1/1     Running   0          8d
reviews-v1-7747d95d85-ts2nr               1/1     Running   0          8d
reviews-v2-57bbcdf465-89b8b               1/1     Running   0          8d
reviews-v3-7ccf5446b5-9l9db               1/1     Running   0          8d
```

![Bookinfo product page](screenshots/bookinfo-productpage.png)

## 2. Secure and visualize the application

![Kiali showing Bookinfo traffic and an mTLS](screenshots/kiali-bookinfo-traffic.png)

## 3. Enforce authorization policies

```sh
devops-with-kubernetes> kubectl exec deploy/curl -- curl -s "http://productpage:9080/productpage"
command terminated with exit code 56

devops-with-kubernetes> kubectl exec deploy/curl -- curl -s "http://productpage:9080/productpage" -X DELETE
RBAC: access denied

devops-with-kubernetes> kubectl exec deploy/reviews-v1 -- curl -s http://productpage:9080/productpage
RBAC: access denied

devops-with-kubernetes> kubectl exec deploy/curl -- curl -s http://productpage:9080/productpage | grep -o "<title>.*</title>"
<title>Simple Bookstore App</title>
```

## 4. Manage traffic

```sh
devops-with-kubernetes> kubectl exec deploy/curl -- sh -c 'for i in $(seq 1 100); do curl -s http://productpage:9080/productpage | grep reviews-v.-; done'
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v2-57bbcdf465-89b8b
                  reviews-v2-57bbcdf465-89b8b
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v2-57bbcdf465-89b8b
                  reviews-v2-57bbcdf465-89b8b
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  reviews-v1-7747d95d85-ts2nr
                  ...
```

![Kiali showing Bookinfo traffic split between services](screenshots/kiali-bookinfo-split-traffic.png)