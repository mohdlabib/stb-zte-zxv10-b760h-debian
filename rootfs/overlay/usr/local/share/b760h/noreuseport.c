/*
 * LD_PRELOAD shim: report success for setsockopt(SO_REUSEPORT) on kernels without it.
 *
 * SO_REUSEPORT arrived in Linux 3.9; the B760H runs 3.4 and answers ENOPROTOOPT. Samba 4.17
 * treats that as fatal ("open_sockets_smbd: No sockets available to bind to"). A single smbd
 * does not need the option, so pretending it was set is harmless. Every other call is untouched.
 *
 * Built by b760h-casaos:  gcc -shared -fPIC -O2 -o b760h-noreuseport.so noreuseport.c -ldl
 * Used by:                /etc/default/samba (export LD_PRELOAD=...), only for smbd.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <sys/socket.h>

#ifndef SO_REUSEPORT
#define SO_REUSEPORT 15
#endif

typedef int (*setsockopt_fn)(int, int, int, const void *, socklen_t);

int setsockopt(int fd, int level, int name, const void *val, socklen_t len)
{
	static setsockopt_fn real;
	int ret;

	if (!real)
		real = (setsockopt_fn)dlsym(RTLD_NEXT, "setsockopt");
	ret = real(fd, level, name, val, len);
	if (ret == -1 && errno == ENOPROTOOPT && level == SOL_SOCKET && name == SO_REUSEPORT) {
		errno = 0;
		return 0;
	}
	return ret;
}
