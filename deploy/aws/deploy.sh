#!/bin/bash
# Weather app on AWS (S6b). One step per call, so each result can be read before the next.
#
#   deploy/aws/deploy.sh registry   once: the ECR repository (registry.yaml)
#   deploy/aws/deploy.sh image      build arm64, push, print the digest      (needs a clean tree)
#   deploy/aws/deploy.sh app        the app stack (app.yaml) pinned to that digest
#   deploy/aws/deploy.sh site       build the web export and publish it behind CloudFront
#   deploy/aws/deploy.sh pipeline   run the pipeline once now instead of waiting for :10
#   deploy/aws/deploy.sh smoke      check the live API, then the page in Chromium and WebKit
#
# Every step reads what it needs from the stacks' outputs; nothing is copied by hand.
# Full walkthrough with the why of each command: docs/DEPLOY.md
set -euo pipefail

REGION="${AWS_REGION:-us-east-1}"
REGISTRY_STACK=weather-app-registry
APP_STACK=weather-app
cd "$(dirname "$0")/../.."

out() { # out STACK KEY: one CloudFormation output value
  aws cloudformation describe-stacks --stack-name "$1" --region "$REGION" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text
}

case "${1:-}" in
registry)
  aws cloudformation deploy --region "$REGION" --stack-name "$REGISTRY_STACK" \
    --template-file deploy/aws/registry.yaml
  echo "Repository: $(out "$REGISTRY_STACK" RepositoryUri)"
  ;;

image)
  if [ -n "$(git status --porcelain)" ]; then
    echo "Commit first: the image tag is the commit, and tags are immutable." >&2
    exit 1
  fi
  REPO="$(out "$REGISTRY_STACK" RepositoryUri)"
  TAG="$(git rev-parse --short HEAD)"
  aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "${REPO%%/*}"
  # --provenance=false: Lambda accepts a plain image manifest, not an attestation index.
  docker buildx build --platform linux/arm64 --provenance=false -f deploy/Dockerfile -t "$REPO:$TAG" --push .
  DIGEST="$(aws ecr describe-images --region "$REGION" --repository-name weather-app \
    --image-ids imageTag="$TAG" --query 'imageDetails[0].imageDigest' --output text)"
  echo "$REPO@$DIGEST" > deploy/aws/.image-uri
  echo "Pushed $REPO:$TAG"
  echo "ImageUri $REPO@$DIGEST (saved to deploy/aws/.image-uri for the app step)"
  ;;

app)
  IMAGE_URI="$(cat deploy/aws/.image-uri)"
  aws cloudformation deploy --region "$REGION" --stack-name "$APP_STACK" \
    --template-file deploy/aws/app.yaml --capabilities CAPABILITY_IAM \
    --parameter-overrides "ImageUri=$IMAGE_URI" "ReservePipelineConcurrency=${RESERVE:-false}"
  echo "Site: $(out "$APP_STACK" URL)"
  ;;

site)
  BUCKET="$(out "$APP_STACK" SiteBucketName)"
  DIST="$(out "$APP_STACK" DistributionId)"
  (cd web && npm run build) # API mode, same origin: CloudFront sends /v1/* to the API
  # Only _next/static is content-hashed, so only it gets the year-long immutable cache.
  aws s3 sync web/out/ "s3://$BUCKET/" --delete --exclude '_next/static/*' --cache-control 'no-cache'
  aws s3 sync web/out/_next/static/ "s3://$BUCKET/_next/static/" --delete \
    --cache-control 'public,max-age=31536000,immutable'
  aws cloudfront create-invalidation --distribution-id "$DIST" --paths '/*' --query 'Invalidation.Id' --output text
  echo "Published to $(out "$APP_STACK" URL)"
  ;;

pipeline)
  FN="$(out "$APP_STACK" PipelineFunctionName)"
  aws lambda invoke --region "$REGION" --function-name "$FN" --cli-read-timeout 310 \
    --payload '{"source": "manual"}' --cli-binary-format raw-in-base64-out /dev/stdout
  echo
  ;;

smoke)
  URL="$(out "$APP_STACK" URL)"
  set -x
  curl -sS -o /dev/null -w '%{http_code} site\n' "$URL/"
  curl -sS -o /dev/null -w '%{http_code} weather\n' -H 'X-Request-ID: deploy-smoke' "$URL/v1/weather?q=Boise%2C%20ID"
  curl -sS "$URL/v1/health/deep" | python3 -m json.tool | head -20
  curl -sS -o /dev/null -w '%{http_code} scores\n' "$URL/v1/scores"
  set +x
  # curl proves the endpoints answer; only a browser proves the page uses them (E23).
  (cd web && node e2e/live.mjs "$URL")
  ;;

*)
  sed -n '2,13p' "$0"
  exit 1
  ;;
esac
