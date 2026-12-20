# 5.6. Trying serverless

I Installed Knative Serving component on my GKE cluster.

## Deploying hello service

```sh
SERVICE_URL=$(kn service describe hello -o url)
curl "$SERVICE_URL"
Hello World!
```

## Autoscaling

Pods scale to zero when I stopped sending requests. Calling the same URL again started a new pod.

![Watching the hello pods terminate and a new pod start](screenshots/autoscaling.png)

## Traffic split

Changing `TARGET` to `Knative` created a second revision. I split traffic 50/50 between the two revisions.

![kn service describe hello showing both revisions at 50%](screenshots/revisions.png)

![Ten requests to the same URL returning both Hello World! and Hello Knative!](screenshots/traffic-split.png)
