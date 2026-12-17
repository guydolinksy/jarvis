#!/usr/bin/env bash
set -euo pipefail
set +x

die() { printf 'Release stopped: %s\n' "$*" >&2; exit 1; }
next_patch() {
    local number='(0|[1-9][0-9]*)'
    [[ $1 =~ ^$number\.$number\.$number$ ]] || die "Expected X.Y.Z, got $1"
    local patch=${BASH_REMATCH[3]}
    (( ${#patch} < 19 )) || die "Patch number too large"
    printf '%s.%s\n' "${1%.*}" "$((patch + 1))"
}

cd "$(dirname "${BASH_SOURCE[0]}")/.."
[[ $# == 0 ]] || die "Use IMAGE_PREFIX and CHART_OCI, no positional arguments"
: "${CHART_OCI:?Set CHART_OCI to oci://registry/namespace without the chart name}"
for cmd in docker helm yq; do
    command -v "$cmd" >/dev/null || die "Missing $cmd"
done
[[ $(yq --version) == *"version v4."* ]] || die "Use Mike Farah yq v4"
registry='^[a-z0-9][a-z0-9.-]*(:[0-9]+)?(/[a-z0-9][a-z0-9._-]*)*$'
[[ $CHART_OCI == oci://* && ${CHART_OCI#oci://} =~ $registry ]] || die "Invalid CHART_OCI"

lock=ci/.release-lock
mkdir "$lock" || die "Another release owns $lock"
cleanup() { rm -rf -- "$lock"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
base=$lock/original
stage=$lock/chart
cp -R chart "$base"
cp -R "$base" "$stage"
prefix=${IMAGE_PREFIX:-$(yq -er '.global.imagePrefix' "$base/values.yaml")}
[[ $prefix == */ && ${prefix%/} =~ $registry && $prefix != registry.example.org/* ]] ||
    die "Set IMAGE_PREFIX to a real registry path ending in /"
[[ $(yq -er '.name' "$base/Chart.yaml") == jarvis ]] || die "Expected Jarvis chart"
release=$(next_patch "$(yq -er '.version' "$base/Chart.yaml")")
components=(be fe slack jabber mattermost)
images=()
tags=()
files=(Chart.yaml)
for component in "${components[@]}"; do
    [[ -f $component/Dockerfile ]] || die "Missing $component/Dockerfile"
    dir=charts/$component
    values=$dir/values.yaml
    repo=$(yq -er '.image.repository' "$base/$values")
    [[ $repo =~ ^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$ ]] ||
        die "Invalid repository for $component"
    tag=$(yq -er '.image.tag' "$base/$values")
    next=$(next_patch "$tag")
    for ((j=0; j<${#images[@]}; j++)); do
        [[ ${images[j]%:*} != "$prefix$repo" ]] || die "Duplicate image repository $repo"
    done
    NAME=$component TAG=$tag yq -e '
        .name == strenv(NAME) and .version == strenv(TAG) and .appVersion == strenv(TAG)
    ' "$base/$dir/Chart.yaml" >/dev/null || die "Inconsistent $component chart"
    NAME=$component TAG=$tag yq -e '
        [.dependencies[] | select(.name == strenv(NAME))] |
        (length == 1) and .[0].version == strenv(TAG) and (.[0].repository // "") == ""
    ' "$base/Chart.yaml" >/dev/null || die "Inconsistent $component dependency"
    files+=("$values" "$dir/Chart.yaml")
    tags+=("$next")
    images+=("$prefix$repo:$next")
done

for i in "${!components[@]}"; do
    docker build --tag "${images[i]}" "${components[i]}"
done
for image in "${images[@]}"; do
    docker push "$image"
done

# Only the private chart copy changes before OCI publication succeeds.
for i in "${!components[@]}"; do
    component=${components[i]}
    dir=$stage/charts/$component
    TAG=${tags[i]} yq -i '.image.tag = strenv(TAG) | .image.tag style="double"' "$dir/values.yaml"
    TAG=${tags[i]} yq -i '.version = strenv(TAG) | .appVersion = strenv(TAG) | .appVersion style="double"' "$dir/Chart.yaml"
    NAME=$component TAG=${tags[i]} yq -i '
        (.dependencies[] | select(.name == strenv(NAME)) | .version) = strenv(TAG) |
        (.dependencies[] | select(.name == strenv(NAME)) | .version) style="double"
    ' "$stage/Chart.yaml"
done
TAG=$release yq -i '.version = strenv(TAG) | .appVersion = strenv(TAG) | .appVersion style="double"' "$stage/Chart.yaml"
PREFIX=$prefix yq -i '.global.imagePrefix = strenv(PREFIX)' "$stage/values.yaml"
helm dependency update "$stage"
helm package "$stage" --destination "$lock"
if [[ -f $base/Chart.lock ]]; then files+=(Chart.lock); fi
diff -qr "$base" chart || die "Chart changed during release"
helm push "$lock/jarvis-$release.tgz" "$CHART_OCI"
printf 'Published %s/jarvis:%s\n' "$CHART_OCI" "$release"
diff -qr "$base" chart || die "Chart changed during upload. Reconcile with the published chart before retrying."

# Replace each file atomically. Undo our writes on a local failure.
written=0
rollback() {
    local i path
    for ((i=0; i<written; i++)); do
        path=${files[i]}
        if cmp -s "chart/$path" "$stage/$path"; then
            mv -f "$base/$path" "chart/$path" || return 1
        fi
    done
}
finish() {
    local result=$?
    trap '' INT TERM
    if (( result != 0 )); then
        printf 'Chart already published. Reconcile local pins before retrying.\n' >&2
        rollback || { printf 'Recovery files retained in %s\n' "$lock" >&2; exit 1; }
    fi
    cleanup
    exit "$result"
}
trap finish EXIT
for path in "${files[@]}"; do
    cp -p "$stage/$path" "$lock/next"
    cmp -s "$base/$path" "chart/$path" || die "Concurrent change to $path"
    written=$((written + 1))
    mv -f "$lock/next" "chart/$path"
done
