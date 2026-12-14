# Build environment for the B760H Debian images (x86_64 host, armhf target).
# Run with --privileged: mmdebstrap needs mounts in the chroot and the build registers
# a qemu-arm binfmt handler when the host has none (removed again at the end).
FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      mmdebstrap arch-test gpg debian-archive-keyring ca-certificates \
      qemu-user-static \
      gcc-arm-linux-gnueabihf libc6-dev-armhf-cross make \
      e2fsprogs fdisk xz-utils file openssl python3 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /src
ENTRYPOINT ["/bin/bash", "/src/build/build.sh"]
