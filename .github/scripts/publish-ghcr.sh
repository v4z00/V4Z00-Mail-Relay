#!/usr/bin/env bash
set -euo pipefail

image=ghcr.io/v4z00/v4z00-mail-relay
sha_tag="sha-${GITHUB_SHA:0:12}"
version=$(<VERSION.txt)
targets=(keepalived queue web worker)
manifest_types=application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json,application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json
channel=
version_tag=

case "$GITHUB_REF" in
  refs/heads/staging) channel=staging ;;
  refs/heads/main) channel=main; version_tag=$version ;;
  refs/tags/v*)
    version_tag=${GITHUB_REF#refs/tags/v}
    if [[ "$version_tag" != "$version" ]] ||
       ! git merge-base --is-ancestor "$GITHUB_SHA" refs/remotes/origin/main; then
      echo "A release tag must match VERSION.txt and point to a commit on main." >&2
      exit 1
    fi
    ;;
  *) exit 1 ;;
esac
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "VERSION.txt must contain a numeric major.minor.patch version." >&2
  exit 1
fi

ref_is_current() {
  local refs commit
  refs=$(git ls-remote origin "$GITHUB_REF" "$GITHUB_REF^{}") || return 2
  # On an annotated tag the peeled commit is listed after the tag object.
  commit=$(awk 'END {print $1}' <<<"$refs")
  [[ "$commit" == "$GITHUB_SHA" ]]
}

if ref_is_current; then
  :
elif [[ $? == 1 ]]; then
  echo "The triggering ref moved. Skipping publication for $GITHUB_SHA."
  exit 0
else
  echo "Could not verify the current triggering ref." >&2
  exit 1
fi

# Credentials exist only for this step and are not passed as CLI arguments.
umask 077
export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)
trap 'rm -rf -- "$DOCKER_CONFIG"' EXIT
printf '%s' "$GITHUB_TOKEN" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin
# Request the same pull/push scope as a Docker push so inspection works even
# before the first image exists. Only an authenticated HTTP 404 means absent.
registry_token=$(
  printf 'user = "%s:%s"\n' "$GITHUB_ACTOR" "$GITHUB_TOKEN" |
    curl --config - --fail --silent --show-error --get https://ghcr.io/token \
      --data-urlencode service=ghcr.io \
      --data-urlencode "scope=repository:${image#ghcr.io/}:pull,push" |
    jq -er '.token'
)
printf 'Authorization: Bearer %s\n' "$registry_token" > "$DOCKER_CONFIG/registry-auth"
unset registry_token
unset GITHUB_TOKEN

tag_for() {
  if [[ "$1" == worker ]]; then
    printf '%s:%s' "$image" "$2"
  else
    printf '%s:%s-%s' "$image" "$1" "$2"
  fi
}

digest_for() {
  local headers code digest
  headers=$(
    curl --silent --show-error --retry 3 --head --write-out '%{http_code}' \
      --header "@$DOCKER_CONFIG/registry-auth" \
      --header "Accept: $manifest_types" \
      "https://ghcr.io/v2/${image#ghcr.io/}/manifests/${1##*:}"
  ) || return 1
  code=${headers: -3}
  case "$code" in
    200)
      digest=$(awk 'tolower($1) == "docker-content-digest:" {gsub(/\r/, "", $2); print $2}' <<< "$headers")
      if [[ ! "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        printf 'Registry returned no valid manifest digest for %s.\n' "$1" >&2
        return 1
      fi
      printf '%s' "$digest"
      ;;
    404) ;;
    *)
      printf 'Unable to inspect %s (HTTP %s).\n' "$1" "$code" >&2
      return 1
      ;;
  esac
}

verify_written_tag() {
  local ref=$1 expected=${2:-} actual
  for delay in 1 2 4 8; do
    actual=$(digest_for "$ref") || return 1
    if [[ -n "$actual" && ( -z "$expected" || "$actual" == "$expected" ) ]]; then
      printf '%s' "$actual"
      return 0
    fi
    sleep "$delay"
  done
  printf 'Registry did not serve the expected manifest for %s.\n' "$ref" >&2
  return 1
}

publish_alias() {
  local ref=$1 digest=$2
  docker buildx imagetools create --prefer-index=false --tag "$ref" "$image@$digest"
  verify_written_tag "$ref" "$digest" >/dev/null
  printf '%s → %s\n' "$ref" "$digest" >> "$GITHUB_STEP_SUMMARY"
}

declare -A digests version_digests
for target in "${targets[@]}"; do
  sha_ref=$(tag_for "$target" "$sha_tag")
  digests[$target]=$(digest_for "$sha_ref")
  if [[ -n "${digests[$target]}" ]]; then
    # A rerun may have different base package bytes. Reuse the published
    # manifest only when its full revision matches this run (short-SHA guard).
    docker pull "$image@${digests[$target]}"
    revision=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' \
      "$image@${digests[$target]}")
    if [[ "$revision" != "$GITHUB_SHA" ]]; then
      echo "$sha_ref already belongs to a different revision." >&2
      exit 1
    fi
  fi
  if [[ -n "$version_tag" ]]; then
    version_ref=$(tag_for "$target" "$version_tag")
    version_digests[$target]=$(digest_for "$version_ref")
    if [[ -n "${version_digests[$target]}" && "${version_digests[$target]}" != "${digests[$target]}" ]]; then
      echo "$version_ref already points to a different manifest; update VERSION.txt for a new main revision." >&2
      exit 1
    fi
  fi
done

for target in "${targets[@]}"; do
  sha_ref=$(tag_for "$target" "$sha_tag")
  if [[ -z "${digests[$target]}" ]]; then
    docker tag "mailrelay-$target:ci" "$sha_ref"
    docker push "$sha_ref"
    digests[$target]=$(verify_written_tag "$sha_ref")
  fi
  if [[ -n "$version_tag" && -z "${version_digests[$target]}" ]]; then
    publish_alias "$(tag_for "$target" "$version_tag")" "${digests[$target]}"
  fi
  printf '%s → %s\n' "$sha_ref" "${digests[$target]}" >> "$GITHUB_STEP_SUMMARY"
done

if [[ -n "$channel" ]]; then
  # Recheck after pushing immutable tags, before updating any moving alias.
  if ref_is_current; then
    for target in "${targets[@]}"; do
      publish_alias "$(tag_for "$target" "$channel")" "${digests[$target]}"
    done
  elif [[ $? == 1 ]]; then
    echo "The triggering ref moved during publication. The branch aliases were skipped."
  else
    echo "Could not recheck the branch. The branch aliases were skipped." >&2
    exit 1
  fi
fi
