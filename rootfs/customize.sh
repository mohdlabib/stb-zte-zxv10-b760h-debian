#!/bin/sh
# Runs INSIDE the armhf Debian chroot (via qemu-user binfmt) after mmdebstrap and the overlay copy.
# Inputs come from /tmp/b760h/build.env, written by build/build.sh.
set -eu

. /tmp/b760h/build.env

echo "[customize] hostname / timezone"
echo "$B760H_HOSTNAME" > /etc/hostname
cat > /etc/hosts <<EOF
127.0.0.1	localhost
127.0.1.1	$B760H_HOSTNAME
::1		localhost ip6-localhost ip6-loopback
ff02::1		ip6-allnodes
ff02::2		ip6-allrouters
EOF
ln -sf "/usr/share/zoneinfo/$B760H_TIMEZONE" /etc/localtime
echo "$B760H_TIMEZONE" > /etc/timezone

echo "[customize] network"
sed -i "s|@FALLBACK_CIDR@|$B760H_FALLBACK_CIDR|" /etc/network/interfaces
sed -i "s|@ROOT_LABEL@|$B760H_ROOT_LABEL|" /etc/fstab
# Give up on DHCP after 30 s at boot; dhclient keeps retrying in the background.
sed -i 's/^#\?timeout .*/timeout 30;/' /etc/dhcp/dhclient.conf
grep -q '^timeout ' /etc/dhcp/dhclient.conf || echo 'timeout 30;' >> /etc/dhcp/dhclient.conf

echo "[customize] Android paranoid-network groups"
# CONFIG_ANDROID_PARANOID_NETWORK: only root and members of these gids may open sockets.
groupadd -f -g 3003 aid_inet
groupadd -f -g 3004 aid_net_raw
groupadd -f -g 3005 aid_net_admin
# Daemons that drop privileges keep only their primary group, so make it aid_inet.
for u in _apt _chrony; do
	if id "$u" >/dev/null 2>&1; then
		usermod -g aid_inet "$u"
	fi
done
# This kernel refuses raw/ICMP sockets even to uid 0 without aid_net_raw (ping: Permission denied).
usermod -aG aid_inet,aid_net_raw root
# Linux 3.4 has no seccomp filter support: chronyd -F 1 (Debian default) dies at start.
sed -i 's/^DAEMON_OPTS=.*/DAEMON_OPTS="-F 0"/' /etc/default/chrony

echo "[customize] users"
usermod -p "$B760H_ROOT_HASH" root
install -d -m 0700 /root/.ssh
if [ -s /tmp/b760h/authorized_keys ]; then
	install -m 0600 /tmp/b760h/authorized_keys /root/.ssh/authorized_keys
fi
if [ -n "${B760H_USER:-}" ]; then
	useradd -m -s /bin/bash -G sudo,aid_inet,aid_net_raw,dialout,audio,video "$B760H_USER"
	usermod -p "$B760H_USER_HASH" "$B760H_USER"
	if [ -s /tmp/b760h/authorized_keys ]; then
		install -d -m 0700 -o "$B760H_USER" -g "$B760H_USER" "/home/$B760H_USER/.ssh"
		install -m 0600 -o "$B760H_USER" -g "$B760H_USER" /tmp/b760h/authorized_keys "/home/$B760H_USER/.ssh/authorized_keys"
	fi
fi

echo "[customize] dropbear"
# -R: create host keys on first start (every box gets its own keys).
DROPBEAR_ARGS="-R"
[ "$B760H_SSH_PASSWORD_AUTH" = "no" ] && DROPBEAR_ARGS="$DROPBEAR_ARGS -s"
# With a key installed, root never needs a password over the network (the user account and sudo
# still can): blocks password guessing on the most valuable account.
[ -s /tmp/b760h/authorized_keys ] && DROPBEAR_ARGS="$DROPBEAR_ARGS -g"
if [ -f /etc/default/dropbear ]; then
	sed -i "s|^#\?DROPBEAR_EXTRA_ARGS=.*|DROPBEAR_EXTRA_ARGS=\"$DROPBEAR_ARGS\"|" /etc/default/dropbear
	grep -q '^DROPBEAR_EXTRA_ARGS=' /etc/default/dropbear || echo "DROPBEAR_EXTRA_ARGS=\"$DROPBEAR_ARGS\"" >> /etc/default/dropbear
	sed -i 's|^#\?NO_START=.*|NO_START=0|' /etc/default/dropbear
fi
rm -f /etc/dropbear/dropbear_*_host_key

echo "[customize] consoles"
# Only tty1 (HDMI, if the kernel exposes a VT) and the UART are useful on this box.
sed -i -E 's/^([2-6]:23:respawn:.*)/#\1/' /etc/inittab
grep -q 'ttyMT0' /etc/inittab || \
	echo 'T0:2345:respawn:/sbin/getty -L ttyMT0 115200 vt100' >> /etc/inittab
echo ttyMT0 >> /etc/securetty 2>/dev/null || true

echo "[customize] busybox helpers"
ln -sf /bin/busybox /sbin/mdev
if ! busybox --list | grep -qx mdev; then
	echo "WARNING: busybox-static has no mdev applet; hotplug will be unavailable" >&2
fi

echo "[customize] services"
chmod 0755 /etc/init.d/b760h-early /etc/init.d/b760h-firstboot /etc/init.d/pm2-root \
	/etc/init.d/b760h-net /etc/init.d/avahi-daemon /usr/local/sbin/*
update-rc.d b760h-early defaults
update-rc.d b760h-firstboot defaults
update-rc.d b760h-net defaults
update-rc.d avahi-daemon defaults
# No RTC on this board; fake-hwclock restores the last known time instead.
update-rc.d -f hwclock.sh remove 2>/dev/null || true

echo "[customize] mDNS (avahi without D-Bus)"
# b760h-net writes the only published A record (/etc/avahi/hosts: active uplink address), so
# eth0's 192.168.2.x fallback address is never announced.
c=/etc/avahi/avahi-daemon.conf
sed -i -e 's/^#\?use-ipv6=.*/use-ipv6=no/' -e 's/^#\?enable-wide-area=.*/enable-wide-area=no/' "$c"
sed -i '/^\[server\]/a enable-dbus=no\nallow-interfaces=eth0,wlan0' "$c"
sed -i '/^\[publish\]/a publish-addresses=no' "$c"
usermod -aG aid_inet avahi
# avahi was the only D-Bus user; do not run the bus daemon.
update-rc.d dbus disable 2>/dev/null || true

echo "[customize] apt sources"
rm -f /etc/apt/sources.list
cat > /etc/apt/sources.list.d/debian.sources <<EOF
Types: deb
URIs: $B760H_MIRROR
Suites: $B760H_SUITE $B760H_SUITE-updates
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: $B760H_SECURITY_MIRROR
Suites: $B760H_SUITE-security
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF

echo "[customize] release marker"
mkdir -p /etc/b760h
cat > /etc/b760h-release <<EOF
B760H_DISPLAY_NAME="$B760H_DISPLAY_NAME"
B760H_DEBIAN_VERSION=$B760H_VERSION
B760H_BUILD_DATE=$B760H_BUILD_DATE
B760H_SUITE=$B760H_SUITE
B760H_ARCH=armhf
EOF
cat > /etc/motd <<EOF

  $B760H_DISPLAY_NAME
  ZTE ZXV10 B760H - Debian $B760H_SUITE (armhf) - build $B760H_VERSION
  Kernel: stock ZTE/MediaTek 3.4 (no systemd; sysvinit + busybox mdev)

  b760h-monitoring install   web dashboard on port 8090 (Beszel)
  b760h-node install         Node.js 22 LTS + PM2 (starts at boot, restores "pm2 save")
  b760h-reboot android       boot stock Android once
  b760h-led power|net        front-panel LEDs
  b760h-android mount        stock Android partitions (read-only) under /mnt/android
  b760h-net wifi-add SSID    Wi-Fi standby uplink (LAN first, Wi-Fi on cable loss)
  b760h-net status           active uplink (lan/wifi), addresses, Wi-Fi signal
  /var/log/b760h-boot.log    every boot and its reason (docs/USAGE.md)

EOF
printf '%s - Debian GNU/Linux 12 \\n \\l\n\n' "$B760H_DISPLAY_NAME" > /etc/issue
printf '%s - Debian GNU/Linux 12\n' "$B760H_DISPLAY_NAME" > /etc/issue.net

echo "[customize] cleanup"
apt-get clean
rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /var/log/*.log /tmp/* /root/.bash_history
find /var/log -type f -exec truncate -s 0 {} +
rm -f /etc/ssh/ssh_host_* 2>/dev/null || true
echo "[customize] done"
