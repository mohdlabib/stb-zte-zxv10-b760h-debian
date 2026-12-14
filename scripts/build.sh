#!/usr/bin/env bash
# Build the B760H images with Docker, locally or on a remote Linux host over SSH.
#
#   scripts/build.sh                      # local Docker (Linux / WSL2)
#   scripts/build.sh --remote gumserv     # remote Docker host (ssh alias), results copied to ./out
#
# Options:
#   --remote HOST   build on HOST (needs ssh + docker there; the build container runs --privileged)
#   --cpus N        CPU limit for the build container (default 2)
#   --keep-remote   keep the remote work directory (default: removed after copying results back)
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
IMAGE=b760h-builder:latest
REMOTE=""
CPUS=2
KEEP_REMOTE=0

while [ $# -gt 0 ]; do
	case "$1" in
		--remote) REMOTE=${2:?--remote needs a host}; shift 2 ;;
		--cpus) CPUS=${2:?}; shift 2 ;;
		--keep-remote) KEEP_REMOTE=1; shift ;;
		-h|--help) sed -n '2,12p' "$0"; exit 0 ;;
		*) echo "unknown option $1" >&2; exit 2 ;;
	esac
done

DOCKER_RUN_ARGS=(--rm --privileged --cpus "$CPUS" --memory 3g)

if [ -z "$REMOTE" ]; then
	command -v docker >/dev/null || { echo "docker not found; use --remote HOST" >&2; exit 1; }
	mkdir -p "$ROOT/out"
	docker build -t "$IMAGE" "$ROOT/build"
	docker run "${DOCKER_RUN_ARGS[@]}" -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
		-v "$ROOT:/src:ro" -v "$ROOT/out:/out" "$IMAGE"
	echo "artifacts in $ROOT/out"
	exit 0
fi

RDIR=".cache/b760h-build-$(date +%Y%m%d%H%M%S)"
echo "==> uploading sources to $REMOTE:~/$RDIR"
tar -C "$ROOT" --exclude=./out --exclude=./backup --exclude=./.tools --exclude=./.git \
	-czf - . | ssh "$REMOTE" "mkdir -p ~/$RDIR/src ~/$RDIR/out && tar -xzf - -C ~/$RDIR/src"

# git metadata is excluded, so pass the version explicitly
VERSION="$(date -u +%Y%m%d)-$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo local)"
if ! git -C "$ROOT" diff --quiet 2>/dev/null; then VERSION="$VERSION-dirty"; fi

echo "==> building on $REMOTE (nice 10, ${CPUS} CPUs)"
# shellcheck disable=SC2029  # variables are meant to expand locally
ssh "$REMOTE" "set -e; cd ~/$RDIR/src
	# BuildKit over a non-interactive ssh session can drop its session (\"no such job\"): retry once
	nice -n 10 docker build --progress=plain -t $IMAGE build >build.log 2>&1 || nice -n 10 docker build --progress=plain -t $IMAGE build >build.log 2>&1 || { tail -30 build.log; exit 1; }
	nice -n 10 docker run ${DOCKER_RUN_ARGS[*]} -e HOST_UID=\$(id -u) -e HOST_GID=\$(id -g) \
		-e B760H_VERSION=$VERSION -v \$PWD:/src:ro -v ~/$RDIR/out:/out $IMAGE"

echo "==> copying artifacts back to ./out"
mkdir -p "$ROOT/out"
ssh "$REMOTE" "tar -C ~/$RDIR/out -cf - ." | tar -C "$ROOT/out" -xf -
chmod 600 "$ROOT/out/credentials.txt" 2>/dev/null || true

if [ "$KEEP_REMOTE" = 0 ]; then
	ssh "$REMOTE" "rm -rf ~/$RDIR"
	echo "==> removed remote work directory"
fi
(cd "$ROOT/out" && sha256sum -c SHA256SUMS)
echo "artifacts in $ROOT/out"
