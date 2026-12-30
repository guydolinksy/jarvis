#!/usr/bin/env bash
set -euo pipefail
set +x

die() {
    local line=${BASH_LINENO[0]}
    printf 'Release stopped at line %s: %s\n' "$line" "$*" >&2
    exit 1
}
next_patch() {
    local number='(0|[1-9][0-9]*)'
    [[ $1 =~ ^$number\.$number\.$number$ ]] || die "Expected X.Y.Z, got $1"
    local patch=${BASH_REMATCH[3]}
    (( ${#patch} < 19 )) || die "Patch number too large"
    printf '%s.%s\n' "${1%.*}" "$((patch + 1))"
}

cd "$(dirname "${BASH_SOURCE[0]}")/.."
export PATH="$HOME/.local/bin:$PATH:/opt/homebrew/bin:/usr/local/bin"
test_run=false
if [[ $# == 1 && $1 == --test ]]; then
    test_run=true
    IMAGE_PREFIX=jarvis-ci.local/
elif [[ $# != 0 ]]; then
    die "Usage: ci/release.sh [--test]"
fi
chart_targets=()
if ! "$test_run"; then
    # An explicit empty namespace disables Docker Hub for private-only releases.
    DOCKERHUB_NAMESPACE=${DOCKERHUB_NAMESPACE-guydo}
    if [[ -n ${CHART_OCI:-} ]]; then
        if [[ $CHART_OCI == https://* ]]; then
            CHART_OCI="oci://${CHART_OCI#https://}"
        fi
        if [[ $CHART_OCI == oci://docker.io/* ]]; then
            CHART_OCI="oci://registry-1.docker.io/${CHART_OCI#oci://docker.io/}"
        fi
        chart_targets+=("$CHART_OCI")
    fi
    if [[ -n ${DOCKERHUB_NAMESPACE:-} ]]; then
        [[ $DOCKERHUB_NAMESPACE =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "Invalid Docker Hub namespace"
        IMAGE_PREFIX=${IMAGE_PREFIX:-docker.io/$DOCKERHUB_NAMESPACE/}
        hub="oci://registry-1.docker.io/$DOCKERHUB_NAMESPACE"
        if [[ ${chart_targets[0]:-} != "$hub" ]]; then
            chart_targets+=("$hub")
        fi
    fi
    [[ ${#chart_targets[@]} -gt 0 ]] || die "Set DOCKERHUB_NAMESPACE or CHART_OCI"
fi
for cmd in docker helm yq tar; do
    command -v "$cmd" >/dev/null || die "Missing $cmd"
done
[[ $(yq --version) == *"version v4."* ]] || die "Use Mike Farah yq v4"
registry='^[a-z0-9][a-z0-9.-]*(:[0-9]+)?(/[a-z0-9][a-z0-9._-]*)*$'
if ! "$test_run"; then
    for target in "${chart_targets[@]}"; do
        [[ ( $target == oci://* || $target == http://* ) && ${target#*://} =~ $registry ]] || die "Invalid chart destination"
    done
fi

lock=ci/.release-lock
mkdir "$lock" || die "Another release owns $lock"
trap 'rm -rf -- "$lock"' EXIT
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
components=(be fe jibre gs mcp slack jabber mattermost teams telegram email)
[[ -d common ]] || die "Missing common build context"
[[ -d connector/alfred ]] || die "Missing connector/alfred build context"
if ! "$test_run"; then
    [[ -f alfred/build-release.sh ]] || die "Missing alfred/build-release.sh"
fi
dockerfiles=()
images=()
tags=()
files=(Chart.yaml)
for component in "${components[@]}"; do
    case "$component" in
        slack|jabber|mattermost|teams|telegram|email) dockerfile="connector/$component/Dockerfile" ;;
        *) dockerfile="$component/Dockerfile" ;;
    esac
    [[ -f $dockerfile ]] || die "Missing $dockerfile"
    dockerfiles+=("$dockerfile")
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
        ((length == 1) and (.[0].version == strenv(TAG)) and ((.[0].repository // "") == ""))
    ' "$base/Chart.yaml" >/dev/null || die "Inconsistent $component dependency"
    files+=("$values" "$dir/Chart.yaml")
    tags+=("$next")
    images+=("$prefix$repo:$next")
done

if ! "$test_run"; then
    # Never allow output from an earlier attempt to satisfy the release checks.
    desktop="$PWD/$lock/alfred"
    mkdir "$desktop"
    printf 'Building Alfred %s\n' "$release"
    bash alfred/build-release.sh "$release" "$desktop"
    package_alfred() {
        local name=$1 versioned=$2 artifact="$desktop/$1"
        [[ -f $artifact && -s $artifact && ! -L $artifact ]] ||
            die "Missing or empty Alfred artifact: $name"
        mv "$artifact" "$lock/downloads/$versioned"
        ln -s "$versioned" "$lock/downloads/$name"
    }
    mkdir "$lock/downloads"
    package_alfred Alfred.dmg "Alfred-$release.dmg"
    package_alfred alfred-linux "alfred-linux-$release"
    if [[ $OSTYPE == darwin* && -z ${ALFRED_WINDOWS_BUILDER:-} ]]; then
        printf 'Skipping Alfred for Windows. ALFRED_WINDOWS_BUILDER is unset on macOS.\n'
    else
        package_alfred Alfred-Setup.exe "Alfred-Setup-$release.exe"
    fi
    output="$PWD/dist/alfred"
    mkdir -p "$output"
    # Install each target before switching its stable download link.
    for link in "$lock/downloads/"*; do
        [[ -L $link ]] || continue
        target=$(readlink "$link")
        mv -f "$lock/downloads/$target" "$output/$target"
        mv -f "$link" "$output/${link##*/}"
    done
    printf 'Alfred packages ready in %s\n' "$output"
fi

readonly platform=linux/amd64
for i in "${!components[@]}"; do
    component=${components[i]}
    build=(docker buildx build --platform "$platform" --load --tag "${images[i]}")
    case "$component" in
        be) "${build[@]}" --target production \
            --build-context common=./common --build-context alfred_connector=./connector/alfred "$component" ;;
        jibre) "${build[@]}" --build-context common=./common "$component" ;;
        fe|mcp) "${build[@]}" "$component" ;;
        *) "${build[@]}" --file "${dockerfiles[i]}" . ;;
    esac
done
for image in "${images[@]}"; do
    actual=$(docker image inspect --platform "$platform" --format '{{.Os}}/{{.Architecture}}' "$image") ||
        die "Cannot inspect $platform image $image"
    [[ $actual == "$platform" ]] || die "Expected $platform for $image, got $actual"
done
if ! "$test_run"; then
    for image in "${images[@]}"; do
        docker push --platform "$platform" "$image"
    done
fi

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
# Ignore unrelated repositories configured on the developer or runner machine.
export HELM_REPOSITORY_CONFIG="$PWD/$lock/repositories.yaml"
export HELM_REPOSITORY_CACHE="$PWD/$lock/repository"
mkdir -p "$HELM_REPOSITORY_CACHE"
helm dependency update "$stage"
helm package "$stage" --destination "$lock"
# Helm expands nested dependencies into directories in the published archive.
archive="$lock/jarvis-$release.tgz"
crds=jarvis/charts/eck-operator/charts/eck-operator-crds
operator_version=$(yq -er '.dependencies[] | select(.name == "eck-operator") | .version' "$stage/Chart.yaml")
tar -xOzf "$archive" "$crds/Chart.yaml" |
    VERSION=$operator_version yq -e '.name == "eck-operator-crds" and .version == strenv(VERSION)' - >/dev/null ||
    die "Missing or mismatched nested eck-operator-crds $operator_version"
tar -tzf "$archive" > "$lock/members"
manifests=()
while IFS= read -r member; do
    case "$member" in
        "$crds"/templates/*.yaml|"$crds"/crds/*.yaml|"$crds"/templates/*.yml|"$crds"/crds/*.yml)
            manifests+=("$member") ;;
    esac
done < "$lock/members"
[[ -n ${manifests[0]:-} ]] || die "No ECK CRD manifests in $archive"
tar -xOzf "$archive" "${manifests[@]}" | grep -F 'elasticsearch.k8s.elastic.co' >/dev/null ||
    die "Missing Elasticsearch API group in nested ECK CRD manifests"
if [[ -f $base/Chart.lock ]]; then files+=(Chart.lock); fi
diff -qr "$base" chart || die "Chart changed during release"
if "$test_run"; then
    helm show chart "$archive" >/dev/null
    printf 'CI test passed. Built %s images and packaged jarvis-%s. No pushes or source changes.\n' "${#images[@]}" "$release"
    exit 0
fi
for target in "${chart_targets[@]}"; do
    destination="oci://${target#*://}"
    push_args=("$archive" "$destination")
    pull_flag=""
    if [[ $target == http://* ]]; then
        push_args+=(--plain-http)
        pull_flag=" --plain-http"
    fi
    helm push "${push_args[@]}" ||
        die "Check previously published destinations before retrying $target"
    printf 'Published %s/jarvis:%s\n' "$target" "$release"
    printf 'Pull with helm pull %s/jarvis --version %s%s\n' "$destination" "$release" "$pull_flag"
done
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
    rm -rf -- "$lock"
    exit "$result"
}
trap finish EXIT
for path in "${files[@]}"; do
    cp -p "$stage/$path" "$lock/next"
    cmp -s "$base/$path" "chart/$path" || die "Concurrent change to $path"
    written=$((written + 1))
    mv -f "$lock/next" "chart/$path"
done
