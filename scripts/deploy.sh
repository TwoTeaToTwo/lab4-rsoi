#!/usr/bin/env bash
set -euo pipefail

: "${NAMESPACE:?NAMESPACE is required}"
: "${DOCKERHUB_USERNAME:?DOCKERHUB_USERNAME is required}"
: "${DOCKER_IMAGE_PREFIX:?DOCKER_IMAGE_PREFIX is required}"
: "${IMAGE_TAG:?IMAGE_TAG is required}"
: "${RUNNER_TEMP:?RUNNER_TEMP is required}"

helm upgrade --install infrastructure charts/infrastructure \
  --namespace "$NAMESPACE" \
  -f deploy/values/infrastructure.yaml \
  -f "$RUNNER_TEMP/infrastructure-values.json" \
  --wait --timeout 10m --history-max 5

for service in bonus-service flight-service ticket-service gateway; do
  args=(
    --namespace "$NAMESPACE"
    -f "deploy/values/$service.yaml"
    --set-string "image.repository=$DOCKERHUB_USERNAME/$DOCKER_IMAGE_PREFIX-$service"
    --set-string "image.tag=$IMAGE_TAG"
    --set 'imagePullSecrets[0].name=registry'
    --wait --timeout 5m --history-max 5
  )
  if [[ "$service" == gateway ]]; then
    args+=(-f "$RUNNER_TEMP/gateway-values.json")
  fi
  helm upgrade --install "$service" charts/service "${args[@]}"
done
