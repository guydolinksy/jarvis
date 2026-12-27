#!/usr/bin/env bash
set -euo pipefail
[[ $# == 2 && $1 =~ ^[0-9A-Za-z][0-9A-Za-z.+_-]*$ ]] || {
    echo 'Usage: alfred/build-release.sh VERSION OUTPUT_DIR' >&2
    exit 2
}
[[ $OSTYPE == darwin* ]] || { echo 'Run the release coordinator on macOS.' >&2; exit 2; }
version=$1
mkdir -p "$2"
output=$(cd "$2" && pwd -P)
cd "$(dirname "$0")"
work=$(mktemp -d "${TMPDIR:-/tmp}/alfred.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/source/src/alfred" "$work/source/packaging" "$work/artifacts"
# Explicit allowlist excludes local settings, vault references, caches and previous builds.
cp requirements.txt "$work/source/"
cp src/main.py "$work/source/src/"
cp src/alfred/{__init__,core,desktop,filesystem,indicator,jarvis,relay,credentials,mcp,service,settings,watcher}.py src/alfred/index.html "$work/source/src/alfred/"
skills="$work/source/src/alfred/skills"
mkdir -p "$skills"
cp src/alfred/skills/__init__.py "$skills/"
for entry in monitor/scan collection/collector upload/batch relay/route pairing/device; do
    workflow=${entry%/*}
    module=${entry#*/}
    src="src/alfred/skills/$workflow"
    dest="$skills/$workflow"
    mkdir -p "$dest/scripts"
    cp "$src/__init__.py" "$src/SKILL.md" "$dest/"
    cp "$src/scripts/__init__.py" "$src/scripts/$module.py" "$dest/scripts/"
done
cp packaging/{build.py,setup.iss} "$work/source/packaging/"

build_remote() (
    host=$1 python=$2 artifact=$3 remote="alfred-build-$(uuidgen)"
    [[ $host != -* && $host != *[[:space:]]* ]] || exit 2
    # SSH and SFTP both start in the builder user's home directory.
    trap 'ssh -o BatchMode=yes "$host" "$python -c \"import shutil,sys; shutil.rmtree(sys.argv[1])\" $remote" || echo "Clean up $remote on the builder" >&2' EXIT
    scp -o BatchMode=yes -r "$work/source" "$host:$remote"
    ssh -o BatchMode=yes "$host" "$python $remote/packaging/build.py $version"
    scp -o BatchMode=yes "$host:$remote/out/$artifact" "$work/artifacts/$artifact"
)

if [[ -n ${ALFRED_WINDOWS_BUILDER:-} ]]; then
    build_remote "$ALFRED_WINDOWS_BUILDER" 'py -3.12' Alfred-Setup.exe
else
    echo 'Skipping Windows on macOS because ALFRED_WINDOWS_BUILDER is unset.'
fi
if [[ -n ${ALFRED_LINUX_BUILDER:-} ]]; then
    build_remote "$ALFRED_LINUX_BUILDER" python3 alfred-linux
else
    cp -R "$work/source" "$work/linux"
    docker run --rm --platform "${ALFRED_LINUX_PLATFORM:-linux/amd64}" \
        -v "$work/linux:/build" -w /build python:3.12-bookworm python packaging/build.py "$version"
    cp "$work/linux/out/alfred-linux" "$work/artifacts/"
fi
chmod +x "$work/artifacts/alfred-linux"
cp -R "$work/source" "$work/mac"
"${ALFRED_MAC_PYTHON:-python3}" "$work/mac/packaging/build.py" "$version"
cp "$work/mac/out/Alfred.dmg" "$work/artifacts/"
for file in "$work/artifacts/"*; do
    [[ -s $file && -f $file && ! -L $file ]] || exit 1
    cp -p "$file" "$output/"
done
