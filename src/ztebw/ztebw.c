/*
 * ztebw - disarm the ZTE "STB Monitor" reboot watchdog of the ZXV10 B760H kernel.
 *
 * Background (reverse engineered from the stock 3.4.67 kernel, see docs/REVERSE-ENGINEERING.md):
 *   - At boot the kernel arms a timer ("STB Monitor %s Start: %d seconds", ~360 s).
 *   - It creates a netlink socket: netlink_kernel_create(&init_net, 17, 0, monitor_input, ...).
 *   - monitor_input() deletes the timer when any message other than "timeout" arrives while armed,
 *     then answers "reply" to nlmsg_pid (unless the message was "cancel").
 *   - If the timer fires, the kernel writes SafeErrCode/MonitorFailedNum into the ZTECFG partition,
 *     prints "ALERT: normmode rootfs fs is destroyed !" and reboots. Repeated failures can push the box
 *     into its "safe" (recovery) firmware.
 *   - On stock Android, libCrashRestore.so performs this handshake by sending "ztebw ok".
 *
 * This tool does exactly the same handshake so that a plain Linux userland can run without Android.
 *
 * Usage: ztebw [-m message] [-t timeout_ms] [-q]
 * Exit:  0 handshake acknowledged ("reply" received)
 *        1 usage / unexpected error
 *        2 kernel has no ZTE monitor netlink unit (socket() failed) - harmless on other kernels
 *        3 message sent but no reply before timeout (timer is still disarmed if it was armed)
 */
#define _GNU_SOURCE
#include <errno.h>
#include <linux/netlink.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#define NETLINK_ZTE_MONITOR 17
#define DEFAULT_MESSAGE "ztebw ok"
#define MAX_PAYLOAD 256

static int quiet;

#define LOG(...) do { if (!quiet) { fprintf(stderr, "ztebw: " __VA_ARGS__); fputc('\n', stderr); } } while (0)

int main(int argc, char **argv)
{
	const char *message = DEFAULT_MESSAGE;
	long timeout_ms = 3000;
	int opt;

	while ((opt = getopt(argc, argv, "m:t:qh")) != -1) {
		switch (opt) {
		case 'm': message = optarg; break;
		case 't': timeout_ms = strtol(optarg, NULL, 10); break;
		case 'q': quiet = 1; break;
		default:
			fprintf(stderr, "usage: %s [-m message] [-t timeout_ms] [-q]\n", argv[0]);
			return opt == 'h' ? 0 : 1;
		}
	}
	if (strlen(message) + 1 > MAX_PAYLOAD || timeout_ms < 0) {
		LOG("invalid arguments");
		return 1;
	}
	if (strcmp(message, "timeout") == 0) {
		/* "timeout" is the kernel's own trigger; sending it would never disarm the timer. */
		LOG("refusing to send \"timeout\"");
		return 1;
	}

	int fd = socket(AF_NETLINK, SOCK_RAW, NETLINK_ZTE_MONITOR);
	if (fd < 0) {
		LOG("netlink unit %d unavailable (%s): no ZTE monitor in this kernel",
		    NETLINK_ZTE_MONITOR, strerror(errno));
		return 2;
	}

	struct sockaddr_nl local = { .nl_family = AF_NETLINK, .nl_pid = (unsigned)getpid() };
	if (bind(fd, (struct sockaddr *)&local, sizeof(local)) < 0) {
		/* pid already taken by another socket: let the kernel choose an address */
		local.nl_pid = 0;
		if (bind(fd, (struct sockaddr *)&local, sizeof(local)) < 0) {
			LOG("bind: %s", strerror(errno));
			close(fd);
			return 1;
		}
	}
	socklen_t alen = sizeof(local);
	if (getsockname(fd, (struct sockaddr *)&local, &alen) < 0) {
		LOG("getsockname: %s", strerror(errno));
		close(fd);
		return 1;
	}

	union {
		struct nlmsghdr nlh;
		char raw[NLMSG_SPACE(MAX_PAYLOAD)];
	} buf;
	memset(&buf, 0, sizeof(buf));
	size_t payload_len = strlen(message) + 1;
	buf.nlh.nlmsg_len = NLMSG_LENGTH(payload_len);
	buf.nlh.nlmsg_type = 0;
	buf.nlh.nlmsg_flags = 0;
	buf.nlh.nlmsg_seq = 1;
	buf.nlh.nlmsg_pid = local.nl_pid; /* the kernel answers to this port id */
	memcpy(NLMSG_DATA(&buf.nlh), message, payload_len);

	struct sockaddr_nl kernel = { .nl_family = AF_NETLINK, .nl_pid = 0, .nl_groups = 0 };
	if (sendto(fd, &buf, buf.nlh.nlmsg_len, 0, (struct sockaddr *)&kernel, sizeof(kernel)) < 0) {
		LOG("sendto: %s", strerror(errno));
		close(fd);
		return 1;
	}
	LOG("sent \"%s\" to netlink unit %d (port %u)", message, NETLINK_ZTE_MONITOR, local.nl_pid);

	struct timeval tv = { .tv_sec = timeout_ms / 1000, .tv_usec = (timeout_ms % 1000) * 1000 };
	setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

	memset(&buf, 0, sizeof(buf));
	ssize_t n = recv(fd, &buf, sizeof(buf), 0);
	close(fd);
	if (n < 0) {
		LOG("no reply within %ld ms (%s)", timeout_ms, strerror(errno));
		return 3;
	}
	if ((size_t)n >= NLMSG_HDRLEN && NLMSG_OK(&buf.nlh, (size_t)n)) {
		size_t len = buf.nlh.nlmsg_len - NLMSG_HDRLEN;
		if (len >= MAX_PAYLOAD)
			len = MAX_PAYLOAD - 1;
		char *text = NLMSG_DATA(&buf.nlh);
		text[len] = '\0';
		LOG("kernel replied \"%s\"", text);
		return strncmp(text, "reply", 5) == 0 ? 0 : 3;
	}
	LOG("malformed reply (%zd bytes)", n);
	return 3;
}
