#!/usr/bin/env bash
# Builds every B760H artifact inside the builder container (see build/Dockerfile).
#
#   /src : repository (read-only is fine)
#   /out : artifacts
#     boot-debian.img        16 MiB BOOTIMG partition image (stock kernel + dual-boot ramdisk)
#     boot-stock.img         copy of the stock image that was wrapped (for restore)
#     b760h-sdcard.img       raw microSD image (MBR + ext4 "B760H_ROOT")
#     rootfs.ext4            the bare root filesystem
#     credentials.txt        generated passwords (mode 0600)
#     packages.manifest, build-info.txt, SHA256SUMS
set -Eeuo pipefail

SRC=${SRC:-/src}
OUT=${OUT:-/out}
WORK=${WORK:-/work}
ROOTFS=$WORK/rootfs
BINFMT_DIR=/proc/sys/fs/binfmt_misc
BINFMT_NAME=b760h-qemu-arm
REGISTERED_BINFMT=0
CHROOT_MOUNTS=()

log()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

cleanup() {
	local m
	for ((i = ${#CHROOT_MOUNTS[@]} - 1; i >= 0; i--)); do
		m=${CHROOT_MOUNTS[$i]}
		umount -l "$m" 2>/dev/null || true
	done
	if [ "$REGISTERED_BINFMT" = 1 ] && [ -e "$BINFMT_DIR/$BINFMT_NAME" ]; then
		echo -1 > "$BINFMT_DIR/$BINFMT_NAME" || true
		log "removed temporary binfmt handler $BINFMT_NAME"
	fi
	if [ -n "${HOST_UID:-}" ] && [ -d "$OUT" ]; then
		chown -R "${HOST_UID}:${HOST_GID:-$HOST_UID}" "$OUT" 2>/dev/null || true
	fi
}
trap cleanup EXIT
trap 'die "failed at line $LINENO: $BASH_COMMAND"' ERR

# ------------------------------------------------------------------------------ config
load_config() {
	# defaults
	B760H_SUITE=bookworm
	B760H_MIRROR=http://deb.debian.org/debian
	B760H_SECURITY_MIRROR=http://security.debian.org/debian-security
	B760H_HOSTNAME=gum-miniserv
	B760H_DISPLAY_NAME="Gum MiniServ"
	B760H_TIMEZONE=Asia/Jakarta
	B760H_FALLBACK_CIDR=192.168.2.2/24
	B760H_AUTHORIZED_KEYS=config/authorized_keys
	B760H_SSH_PASSWORD_AUTH=yes
	B760H_USER=
	B760H_STOCK_BOOT=input/boot.img
	B760H_ROOT_LABEL=B760H_ROOT
	B760H_ROOTFS_SIZE_MB=2048
	B760H_COMPRESS=0
	if [ -f "$SRC/config/b760h.conf" ]; then
		# shellcheck disable=SC1091
		. "$SRC/config/b760h.conf"
		log "config: config/b760h.conf"
	else
		log "config: defaults (create config/b760h.conf to customise)"
	fi
	B760H_VERSION=${B760H_VERSION:-$(date -u +%Y%m%d)-$(cd "$SRC" && git rev-parse --short HEAD 2>/dev/null || echo local)}
	B760H_BUILD_DATE=$(date -u +%Y-%m-%dT%H:%M:%SZ)

	[[ "$B760H_HOSTNAME" =~ ^[a-z0-9-]{1,63}$ ]] || die "invalid B760H_HOSTNAME"
	[[ "$B760H_DISPLAY_NAME" =~ ^[A-Za-z0-9\ ._-]{1,40}$ ]] || die "invalid B760H_DISPLAY_NAME"
	[[ "$B760H_ROOT_LABEL" =~ ^[A-Za-z0-9_-]{1,16}$ ]] || die "invalid B760H_ROOT_LABEL (max 16 chars)"
	[[ "$B760H_FALLBACK_CIDR" =~ ^[0-9.]+/[0-9]+$ ]] || die "invalid B760H_FALLBACK_CIDR"
	[[ "$B760H_ROOTFS_SIZE_MB" =~ ^[0-9]+$ ]] && [ "$B760H_ROOTFS_SIZE_MB" -ge 1024 ] || die "B760H_ROOTFS_SIZE_MB must be >= 1024"
	[[ "$B760H_TIMEZONE" =~ ^[A-Za-z0-9_+/-]+$ ]] || die "invalid B760H_TIMEZONE"
	if [ -n "$B760H_USER" ] && ! [[ "$B760H_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
		die "invalid B760H_USER"
	fi
	STOCK_BOOT=$SRC/$B760H_STOCK_BOOT
	if [ ! -f "$STOCK_BOOT" ]; then
		warn "stock boot image $B760H_STOCK_BOOT not found: skipping boot-debian.img."
		warn "After backing up YOUR BOOTIMG run: python tools/b760h.py build-boot"
		STOCK_BOOT=""
	fi
}

# ------------------------------------------------------------------------------ binfmt
setup_binfmt() {
	local probe=/usr/arm-linux-gnueabihf/lib/ld-linux-armhf.so.3
	[ -d "$BINFMT_DIR" ] || die "$BINFMT_DIR missing"
	[ -e "$BINFMT_DIR/register" ] || mount -t binfmt_misc binfmt_misc "$BINFMT_DIR"
	if "$probe" --help >/dev/null 2>&1; then
		log "binfmt: host already runs ARM binaries"
		return
	fi
	log "binfmt: registering temporary handler $BINFMT_NAME (qemu-arm-static, fix-binary)"
	echo ":$BINFMT_NAME:M::\\x7fELF\\x01\\x01\\x01\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x02\\x00\\x28\\x00:\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\x00\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\xfe\\xff\\xff\\xff:/usr/bin/qemu-arm-static:F" \
		> "$BINFMT_DIR/register"
	REGISTERED_BINFMT=1
	"$probe" --help >/dev/null 2>&1 || die "ARM emulation still not working"
}

# ------------------------------------------------------------------------------ steps
build_ztebw() {
	log "compiling ztebw (static armhf)"
	make -s -C "$SRC/src/ztebw" OUT="$WORK"
	file "$WORK/ztebw" | grep -q 'statically linked' || die "ztebw is not static"
}

build_rootfs() {
	local pkgs
	pkgs=$(sed -e 's/#.*//' -e '/^[[:space:]]*$/d' "$SRC/rootfs/packages.txt" | tr -s '[:space:]' ',' | sed 's/,$//')
	log "mmdebstrap $B760H_SUITE armhf ($(tr ',' '\n' <<<"$pkgs" | wc -l) extra packages)"
	rm -rf "$ROOTFS"
	mmdebstrap --mode=root --variant=minbase --arch=armhf \
		--include="$pkgs" \
		--dpkgopt="$SRC/rootfs/overlay/etc/dpkg/dpkg.cfg.d/90-b760h-nodoc" \
		--aptopt='Acquire::Retries "5"' \
		--aptopt='APT::Install-Recommends "false"' \
		"$B760H_SUITE" "$ROOTFS" \
		"deb $B760H_MIRROR $B760H_SUITE main" \
		"deb $B760H_MIRROR $B760H_SUITE-updates main" \
		"deb $B760H_SECURITY_MIRROR $B760H_SUITE-security main"
	[ ! -e "$ROOTFS/lib/systemd/systemd" ] || die "systemd got installed; it cannot run on Linux 3.4"
	[ -x "$ROOTFS/sbin/init" ] || die "no /sbin/init in rootfs"
}

install_overlay() {
	log "installing overlay"
	local f mode
	(cd "$SRC/rootfs/overlay" && find . -type f) | while read -r f; do
		f=${f#./}
		case "$f" in
			etc/init.d/*|usr/local/sbin/*) mode=0755 ;;
			*) mode=0644 ;;
		esac
		install -D -o root -g root -m "$mode" "$SRC/rootfs/overlay/$f" "$ROOTFS/$f"
		# files edited on Windows must not carry CRLF line endings
		sed -i 's/\r$//' "$ROOTFS/$f"
	done
	install -D -o root -g root -m 0755 "$WORK/ztebw" "$ROOTFS/usr/local/sbin/ztebw"
}

gen_password() { openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | cut -c1-16; }

customize_rootfs() {
	log "customizing rootfs (in chroot)"
	local root_pw user_pw="" keys="$SRC/$B760H_AUTHORIZED_KEYS"
	root_pw=$(gen_password)
	install -d -m 0700 "$ROOTFS/tmp/b760h"
	{
		printf 'B760H_%s=%q\n' \
			HOSTNAME "$B760H_HOSTNAME" DISPLAY_NAME "$B760H_DISPLAY_NAME" TIMEZONE "$B760H_TIMEZONE" FALLBACK_CIDR "$B760H_FALLBACK_CIDR" \
			SSH_PASSWORD_AUTH "$B760H_SSH_PASSWORD_AUTH" MIRROR "$B760H_MIRROR" \
			SECURITY_MIRROR "$B760H_SECURITY_MIRROR" SUITE "$B760H_SUITE" VERSION "$B760H_VERSION" \
			BUILD_DATE "$B760H_BUILD_DATE" USER "$B760H_USER" ROOT_LABEL "$B760H_ROOT_LABEL"
		printf 'B760H_ROOT_HASH=%q\n' "$(openssl passwd -6 "$root_pw")"
		if [ -n "$B760H_USER" ]; then
			user_pw=$(gen_password)
			printf 'B760H_USER_HASH=%q\n' "$(openssl passwd -6 "$user_pw")"
		fi
	} > "$ROOTFS/tmp/b760h/build.env"
	if [ -n "$B760H_AUTHORIZED_KEYS" ] && [ -s "$keys" ]; then
		grep -E '^(ssh-(ed25519|rsa)|ecdsa-sha2-nistp(256|384|521)) ' "$keys" > "$ROOTFS/tmp/b760h/authorized_keys" \
			|| die "$B760H_AUTHORIZED_KEYS contains no valid public key"
		log "authorized_keys: $(wc -l < "$ROOTFS/tmp/b760h/authorized_keys") key(s)"
	else
		warn "no SSH public key ($B760H_AUTHORIZED_KEYS): password login only"
	fi
	install -m 0755 "$SRC/rootfs/customize.sh" "$ROOTFS/tmp/b760h/customize.sh"
	sed -i 's/\r$//' "$ROOTFS/tmp/b760h/customize.sh"

	mount -t proc proc "$ROOTFS/proc"; CHROOT_MOUNTS+=("$ROOTFS/proc")
	chroot "$ROOTFS" /bin/sh /tmp/b760h/customize.sh
	chroot "$ROOTFS" dpkg-query -W -f='${Package} ${Version}\n' > "$OUT/packages.manifest"
	umount "$ROOTFS/proc"; CHROOT_MOUNTS=()
	rm -rf "$ROOTFS/tmp/b760h"

	umask 077
	{
		echo "# B760H Debian $B760H_VERSION - generated $B760H_BUILD_DATE"
		echo "# Keep this file private. Change the passwords after first login (passwd)."
		echo "root: $root_pw"
		if [ -n "$B760H_USER" ]; then
			echo "$B760H_USER: $user_pw"
		fi
	} > "$OUT/credentials.txt"
	umask 022
}

# Ramdisk overlay (init, boot.conf, static busybox + ztebw). Exported to out/initramfs so the boot
# image can also be (re)built later on any OS with: python tools/b760h.py build-boot
build_initramfs_overlay() {
	log "assembling ramdisk overlay"
	local ird=$OUT/initramfs bb="$ROOTFS/bin/busybox"
	file -L "$bb" | grep -q 'statically linked' || die "rootfs busybox is not static (is busybox-static installed?)"
	rm -rf "$ird"
	install -d "$ird/bin"
	install -m 0755 "$SRC/initramfs/init" "$ird/init"
	sed "s/^ROOT_LABEL=.*/ROOT_LABEL=\"$B760H_ROOT_LABEL\"/" "$SRC/initramfs/boot.conf" > "$ird/boot.conf"
	sed -i 's/\r$//' "$ird/init" "$ird/boot.conf"
	install -m 0755 "$bb" "$ird/bin/busybox"
	install -m 0755 "$WORK/ztebw" "$ird/bin/ztebw"
	# capture first: `busybox --list | grep -q` dies of SIGPIPE under pipefail
	local applets
	applets=$("$ird/bin/busybox" --list)
	for applet in sh mount umount switch_root findfs mknod sleep mv chmod ln mkdir dirname rm sync; do
		grep -qx "$applet" <<<"$applets" || die "busybox lacks applet '$applet' needed by /init"
	done
}

build_boot_image() {
	[ -n "$STOCK_BOOT" ] || return 0
	log "building boot-debian.img from $B760H_STOCK_BOOT"
	local ird=$OUT/initramfs
	rm -rf "$WORK/stock"

	python3 "$SRC/tools/mtkimg.py" info "$STOCK_BOOT"
	python3 "$SRC/tools/mtkimg.py" unpack "$STOCK_BOOT" "$WORK/stock"
	python3 "$SRC/tools/mtkimg.py" mkramdisk --base "$WORK/stock/ramdisk.mtk" --overlay "$ird" \
		--manifest "$SRC/initramfs/manifest.txt" --out "$WORK/ramdisk.new" -v
	python3 "$SRC/tools/mtkimg.py" repack "$WORK/stock" "$OUT/boot-debian.img" --ramdisk "$WORK/ramdisk.new" --pad
	python3 "$SRC/tools/mtkimg.py" info "$OUT/boot-debian.img"
	cp "$STOCK_BOOT" "$OUT/boot-stock.img"
}

build_sdcard_image() {
	local size=$B760H_ROOTFS_SIZE_MB fs=$OUT/rootfs.ext4 img=$OUT/b760h-sdcard.img
	log "creating ext4 root filesystem (${size} MiB, label $B760H_ROOT_LABEL)"
	rm -f "$fs" "$img"
	# Feature set limited to what the stock Linux 3.4 ext4 driver understands.
	mkfs.ext4 -q -F -L "$B760H_ROOT_LABEL" -m 1 -I 256 \
		-O '^metadata_csum,^metadata_csum_seed,^64bit,^orphan_file' \
		-E lazy_itable_init=0,lazy_journal_init=0 \
		-d "$ROOTFS" "$fs" "${size}M"
	e2fsck -fn "$fs" >/dev/null
	dumpe2fs -h "$fs" 2>/dev/null | grep -E '^Filesystem features|^Block count|^Free blocks'

	log "creating microSD image"
	truncate -s "$((size + 2))M" "$img"
	printf 'label: dos\nstart=2048, type=83\n' | sfdisk -q "$img"
	dd if="$fs" of="$img" bs=1M seek=1 conv=notrunc,sparse status=none
	sfdisk -l "$img"
	if [ "$B760H_COMPRESS" = 1 ]; then
		log "compressing sdcard image"
		xz -T0 -6 -k -f "$img"
	fi
}

write_info() {
	log "writing checksums"
	{
		echo "version=$B760H_VERSION"
		echo "build_date=$B760H_BUILD_DATE"
		echo "suite=$B760H_SUITE"
		[ -z "$STOCK_BOOT" ] || echo "stock_boot_sha256=$(sha256sum "$STOCK_BOOT" | cut -d' ' -f1)"
		echo "rootfs_used=$(du -sh --apparent-size "$ROOTFS" | cut -f1)"
	} > "$OUT/build-info.txt"
	local files=(b760h-sdcard.img rootfs.ext4 initramfs/init initramfs/boot.conf initramfs/bin/busybox initramfs/bin/ztebw)
	local f
	for f in boot-debian.img boot-stock.img; do
		if [ -f "$OUT/$f" ]; then files+=("$f"); fi
	done
	(cd "$OUT" && sha256sum "${files[@]}" > SHA256SUMS)
}

main() {
	mkdir -p "$OUT" "$WORK"
	load_config
	setup_binfmt
	build_ztebw
	build_rootfs
	install_overlay
	customize_rootfs
	build_initramfs_overlay
	build_boot_image
	build_sdcard_image
	write_info
	log "done: $(ls -1 "$OUT" | tr '\n' ' ')"
}

main "$@"
