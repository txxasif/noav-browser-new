/* Deep Android 13 runtime realism library (x86_64 & x86) for Redroid.
 * Compiled freestanding with -nostdlib against versionless Bionic stubs.
 * Active ONLY after setresuid(uid >= 10000) so system daemons & adbd stay untouched.
 */

#if defined(__x86_64__)
typedef unsigned long usize_t;
typedef long isize_t;
typedef unsigned long off_t_a;
typedef unsigned int uid_t_a;
typedef int pid_t_a;
#define NR_memfd_create 319L
static long sys_memfd(const char *name, unsigned int flags) {
    long ret;
    __asm__ volatile("syscall" : "=a"(ret) : "a"(NR_memfd_create), "D"(name), "S"((long)flags) : "rcx", "r11", "memory");
    return ret;
}
#else
typedef unsigned int usize_t;
typedef int isize_t;
typedef long long off_t_a;
typedef unsigned int uid_t_a;
typedef int pid_t_a;
#define NR_memfd_create 356
static long sys_memfd(const char *name, unsigned int flags) {
    long ret;
    __asm__ volatile("int $0x80" : "=a"(ret) : "a"(NR_memfd_create), "b"(name), "c"(flags) : "memory");
    return ret;
}
#endif

typedef int jint;
typedef long long jlong;
typedef float jfloat;
typedef unsigned char jboolean;
typedef void *jobject;
typedef jobject jclass;
typedef jobject jstring;
typedef jobject jfloatArray;
typedef void *jmethodID;
typedef void *jfieldID;
typedef struct { const char *name; const char *signature; void *fnPtr; } JNINativeMethod;
typedef void *const *JNIEnv;
typedef void *const *JavaVM;

#define JNI_FN(env, idx) ((void *)(*(env))[idx])
#define JNI_OK 0
#define JNI_VERSION_1_6 0x00010006
#define AT_FDCWD (-100)
#define O_RDONLY 0
#define O_CREAT 0100
#define SEEK_SET 0
#define ENOENT 2

extern void *dlopen(const char *, int);
extern void *dlsym(void *, const char *);
extern int *__errno(void);
extern char **environ;
extern int __android_log_print(int prio, const char *tag, const char *fmt, ...);

/* Tiny freestanding string/mem helpers */
static usize_t c_strlen(const char *s) {
    usize_t n = 0;
    if (!s) return 0;
    while (s[n]) n++;
    return n;
}
static int c_streq(const char *a, const char *b) {
    if (!a || !b) return 0;
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}
static int c_startswith(const char *s, const char *p) {
    if (!s || !p) return 0;
    while (*p) { if (*s++ != *p++) return 0; }
    return 1;
}
static const char *c_strstr(const char *hay, const char *ndl) {
    if (!hay || !ndl) return (void *)0;
    if (!*ndl) return hay;
    for (; *hay; hay++) {
        const char *h = hay, *n = ndl;
        while (*h && *n && *h == *n) { h++; n++; }
        if (!*n) return hay;
    }
    return (void *)0;
}
static void c_strcpy_lim(char *dst, const char *src, usize_t lim) {
    if (!dst || lim == 0) return;
    usize_t i = 0;
    if (src) {
        while (src[i] && i + 1 < lim) { dst[i] = src[i]; i++; }
    }
    dst[i] = '\0';
}
static void *c_memcpy(void *dst, const void *src, usize_t n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    for (usize_t i = 0; i < n; i++) d[i] = s[i];
    return dst;
}
static int c_endswith(const char *s, const char *sfx) {
    usize_t ls = c_strlen(s), lq = c_strlen(sfx);
    if (ls < lq) return 0;
    return c_streq(s + (ls - lq), sfx);
}

/* Original Bionic function pointers resolved strictly via dlopen("libc.so", ...) */
static int (*o_setresuid)(uid_t_a, uid_t_a, uid_t_a) = 0;
static int (*o_open)(const char *, int, ...) = 0;
static int (*o_open64)(const char *, int, ...) = 0;
static int (*o_openat)(int, const char *, int, ...) = 0;
static int (*o_openat64)(int, const char *, int, ...) = 0;
static int (*o___open_2)(const char *, int) = 0;
static int (*o___openat_2)(int, const char *, int) = 0;
static void *(*o_fopen)(const char *, const char *) = 0;
static void *(*o_fdopen)(int, const char *) = 0;
static isize_t (*o_read)(int, void *, usize_t) = 0;
static isize_t (*o_write)(int, const void *, usize_t) = 0;
static off_t_a (*o_lseek)(int, off_t_a, int) = 0;
static int (*o_close)(int) = 0;
static int (*o_stat)(const char *, void *) = 0;
static int (*o_stat64)(const char *, void *) = 0;
static int (*o_lstat)(const char *, void *) = 0;
static int (*o_lstat64)(const char *, void *) = 0;
static int (*o_fstatat)(int, const char *, void *, int) = 0;
static int (*o_fstatat64)(int, const char *, void *, int) = 0;
static int (*o_access)(const char *, int) = 0;
static int (*o_faccessat)(int, const char *, int, int) = 0;
static void *(*o_opendir)(const char *) = 0;
static isize_t (*o_readlink)(const char *, char *, usize_t) = 0;
static isize_t (*o_readlinkat)(int, const char *, char *, usize_t) = 0;
static int (*o_uname)(void *) = 0;
static int (*o_prop_get)(const char *, char *) = 0;
static const void *(*o_prop_find)(const char *) = 0;
static void (*o_prop_read_cb)(const void *, void (*)(void *, const char *, const char *, unsigned int), void *) = 0;
static const unsigned char *(*o_glGetString)(unsigned int) = 0;
static const unsigned char *(*o_glGetStringi)(unsigned int, unsigned int) = 0;
static void (*o_glGetIntegerv)(unsigned int, int *) = 0;
static const char *(*o_eglQueryString)(void *, int) = 0;
static void *(*o_eglGetProcAddress)(const char *) = 0;

static void *h_libc = 0;
static int g_app_active = 0;
static int g_in_hook = 0;

/* Config populated from /data/.realism/realism.env after specialization */
static char g_cfg_raw[2048] = "";
static char g_gl_vendor[96] = "ARM";
static char g_gl_renderer[128] = "Mali-G68";
static char g_gl_version[96] = "OpenGL ES 3.2 v1.r38p1";
static char g_boot_hw[64] = "qcom";
static char g_board[64] = "qcom";
static char g_egl_drv[32] = "mali";
static char g_kernel_rel[96] = "5.10.107-android13-8-00019-g0000000000-ab9967125";

static void resolve_all(void) {
    if (!h_libc) h_libc = dlopen("libc.so", 1);
    if (h_libc && !o_openat) {
        o_setresuid = dlsym(h_libc, "setresuid");
        o_open = dlsym(h_libc, "open");
        o_open64 = dlsym(h_libc, "open64");
        o_openat = dlsym(h_libc, "openat");
        o_openat64 = dlsym(h_libc, "openat64");
        o___open_2 = dlsym(h_libc, "__open_2");
        o___openat_2 = dlsym(h_libc, "__openat_2");
        o_fopen = dlsym(h_libc, "fopen");
        o_fdopen = dlsym(h_libc, "fdopen");
        o_read = dlsym(h_libc, "read");
        o_write = dlsym(h_libc, "write");
        o_lseek = dlsym(h_libc, "lseek");
        o_close = dlsym(h_libc, "close");
        o_stat = dlsym(h_libc, "stat");
        o_stat64 = dlsym(h_libc, "stat64");
        o_lstat = dlsym(h_libc, "lstat");
        o_lstat64 = dlsym(h_libc, "lstat64");
        o_fstatat = dlsym(h_libc, "fstatat");
        o_fstatat64 = dlsym(h_libc, "fstatat64");
        o_access = dlsym(h_libc, "access");
        o_faccessat = dlsym(h_libc, "faccessat");
        o_opendir = dlsym(h_libc, "opendir");
        o_readlink = dlsym(h_libc, "readlink");
        o_readlinkat = dlsym(h_libc, "readlinkat");
        o_uname = dlsym(h_libc, "uname");
        o_prop_get = dlsym(h_libc, "__system_property_get");
        o_prop_find = dlsym(h_libc, "__system_property_find");
        o_prop_read_cb = dlsym(h_libc, "__system_property_read_callback");
    }
}

static void cfg_lookup(const char *key, char *out, usize_t lim) {
    usize_t kl = c_strlen(key);
    const char *p = g_cfg_raw;
    while (*p) {
        const char *eol = p;
        while (*eol && *eol != '\n' && *eol != '\r') eol++;
        if (c_startswith(p, key) && p[kl] == '=') {
            const char *v = p + kl + 1;
            usize_t vl = (usize_t)(eol - v);
            if (vl >= lim) vl = lim - 1;
            c_memcpy(out, v, vl);
            out[vl] = '\0';
            return;
        }
        p = (*eol) ? eol + 1 : eol;
    }
}

static void load_config_file(void) {
    if (!o_openat || !o_read || !o_close) return;
    int fd = o_openat(AT_FDCWD, "/data/.realism/realism.env", O_RDONLY, 0);
    if (fd >= 0) {
        isize_t n = o_read(fd, g_cfg_raw, sizeof(g_cfg_raw) - 1);
        if (n > 0) g_cfg_raw[n] = '\0';
        o_close(fd);
        cfg_lookup("GL_VENDOR", g_gl_vendor, sizeof(g_gl_vendor));
        cfg_lookup("GL_RENDERER", g_gl_renderer, sizeof(g_gl_renderer));
        cfg_lookup("BOOT_HW", g_boot_hw, sizeof(g_boot_hw));
        cfg_lookup("BOARD", g_board, sizeof(g_board));
        cfg_lookup("KERNEL_REL", g_kernel_rel, sizeof(g_kernel_rel));
        if (c_strstr(g_gl_vendor, "Qualcomm") || c_strstr(g_gl_renderer, "Adreno")) {
            c_strcpy_lim(g_egl_drv, "adreno", sizeof(g_egl_drv));
        } else {
            c_strcpy_lim(g_egl_drv, "mali", sizeof(g_egl_drv));
        }
    }
}

/* --------------------------------------------------------------------------
 * Path stealth + synthetic /proc & /sys/fs/selinux/enforce memfds
 * -------------------------------------------------------------------------- */
static int is_hidden_path(const char *p) {
    if (!p || !*p) return 0;
    if (c_streq(p, "/sbin") || c_startswith(p, "/sbin/")) return 1;
    if (c_streq(p, "/data/adb") || c_startswith(p, "/data/adb/")) return 1;
    if (c_streq(p, "/data/.realism") || c_startswith(p, "/data/.realism/")) return 1;
    if (c_streq(p, "/system/xbin") || c_startswith(p, "/system/xbin/")) return 1;
    if (c_streq(p, "/system/app/Superuser.apk")) return 1;
    if (c_startswith(p, "/sys/devices/LNXSYSTM:00") || c_startswith(p, "/sys/devices/platform/ACPI0003:00")) return 1;
    if (c_startswith(p, "/sys/class/power_supply/BAT0") || c_startswith(p, "/sys/class/power_supply/AC")
        || c_startswith(p, "/sys/class/power_supply/ucsi-")) return 1;
    if (c_endswith(p, "/su") || c_endswith(p, "/magisk") || c_endswith(p, "/resetprop")) return 1;
    if (c_strstr(p, "libhoudini") || c_strstr(p, "libzygisk") || c_strstr(p, "igrealism")) return 1;
    return 0;
}

static int is_selinux_enforce(const char *p) {
    return p && c_streq(p, "/sys/fs/selinux/enforce");
}

static int make_memfd_text(const char *txt, usize_t len) {
    int fd = (int)sys_memfd("anon", 0);
    if (fd < 0) return -1;
    if (o_write && len > 0) (void)o_write(fd, txt, len);
    if (o_lseek) (void)o_lseek(fd, 0, SEEK_SET);
    return fd;
}

static int filter_mounts_or_maps(const char *path, int is_mounts) {
    int rfd = o_openat(AT_FDCWD, path, O_RDONLY, 0);
    if (rfd < 0) return rfd;
    int mfd = (int)sys_memfd("proc", 0);
    if (mfd < 0) return rfd;

    if (is_mounts) {
        const char *hdr = "/dev/block/dm-0 / ext4 ro,seclabel,relatime 0 0\n";
        (void)o_write(mfd, hdr, c_strlen(hdr));
    }

    char rbuf[4096];
    char line[2048];
    usize_t llen = 0;
    for (;;) {
        isize_t r = o_read(rfd, rbuf, sizeof(rbuf));
        if (r <= 0) break;
        for (isize_t i = 0; i < r; i++) {
            char ch = rbuf[i];
            if (ch == '\n' || llen >= sizeof(line) - 2) {
                line[llen] = '\0';
                int drop = 0;
                if (is_mounts) {
                    if (c_strstr(line, "containerd") || c_strstr(line, "overlay") || c_strstr(line, "magisk")
                        || c_strstr(line, "/sbin") || c_strstr(line, "/system/xbin") || c_strstr(line, ".realism")
                        || c_strstr(line, " / 9p") || c_strstr(line, "virtio")) {
                        drop = 1;
                    }
                } else {
                    if (c_strstr(line, "igrealism") || c_strstr(line, "magisk") || c_strstr(line, ".realism")) {
                        drop = 1;
                    }
                }
                if (!drop && llen > 0) {
                    line[llen] = '\n';
                    (void)o_write(mfd, line, llen + 1);
                }
                llen = 0;
                if (ch != '\n') line[llen++] = ch;
            } else {
                line[llen++] = ch;
            }
        }
    }
    if (llen > 0) {
        line[llen] = '\0';
        int drop = is_mounts
            ? (c_strstr(line, "containerd") || c_strstr(line, "overlay") || c_strstr(line, "magisk") || c_strstr(line, ".realism"))
            : (c_strstr(line, "igrealism") || c_strstr(line, "magisk") || c_strstr(line, ".realism"));
        if (!drop) {
            line[llen] = '\n';
            (void)o_write(mfd, line, llen + 1);
        }
    }
    o_close(rfd);
    (void)o_lseek(mfd, 0, SEEK_SET);
    return mfd;
}

static int redirect_proc_path(const char *path) {
    if (!path) return -99;
    if (c_streq(path, "/sys/fs/selinux/enforce")) return make_memfd_text("1", 1);
    if (c_streq(path, "/proc/mounts") || c_streq(path, "/proc/self/mounts")) return filter_mounts_or_maps(path, 1);
    if (c_streq(path, "/proc/maps") || c_streq(path, "/proc/self/maps")) return filter_mounts_or_maps(path, 0);
    if (c_streq(path, "/proc/self/cpuset")) return make_memfd_text("/background\n", 12);
    if (c_streq(path, "/proc/sys/kernel/osrelease")) {
        char buf[128];
        c_strcpy_lim(buf, g_kernel_rel, sizeof(buf) - 2);
        usize_t n = c_strlen(buf);
        buf[n++] = '\n'; buf[n] = '\0';
        return make_memfd_text(buf, n);
    }
    if (c_streq(path, "/proc/sys/kernel/version")) {
        const char *kv = "#1 SMP PREEMPT Wed Aug 9 10:22:31 UTC 2023\n";
        return make_memfd_text(kv, c_strlen(kv));
    }
    if (c_streq(path, "/proc/bus/input/devices")) {
        const char *inp =
            "I: Bus=0018 Vendor=2808 Product=0101 Version=0100\n"
            "N: Name=\"goodix_ts\"\n"
            "P: Phys=i2c-0/0-0038/input0\n"
            "S: Sysfs=/devices/platform/soc/input/input0\n"
            "U: Uniq=\n"
            "H: Handlers=event0\n"
            "B: PROP=2\n"
            "B: EV=b\n"
            "B: KEY=400 0 0 0 0 0\n"
            "B: ABS=261800000000003\n\n"
            "I: Bus=0019 Vendor=0001 Product=0001 Version=0100\n"
            "N: Name=\"gpio-keys\"\n"
            "P: Phys=gpio-keys/input0\n"
            "S: Sysfs=/devices/platform/soc/soc:gpio_keys/input/input1\n"
            "U: Uniq=\n"
            "H: Handlers=kbd event1\n"
            "B: PROP=0\n"
            "B: EV=3\n"
            "B: KEY=1c 0 0 0 0\n\n";
        return make_memfd_text(inp, c_strlen(inp));
    }
    if (c_startswith(path, "/sys/class/thermal/thermal_zone") && c_endswith(path, "/type")) {
        return make_memfd_text("soc_therm\n", 10);
    }
    return -99;
}

typedef struct {
    char sysname[65];
    char nodename[65];
    char release[65];
    char version[65];
    char machine[65];
    char domainname[65];
} utsname_a;

__attribute__((visibility("default")))
int uname(void *buf) {
    resolve_all();
    int rc = o_uname ? o_uname(buf) : -1;
    if (rc == 0 && g_app_active && buf) {
        utsname_a *u = (utsname_a *)buf;
        c_strcpy_lim(u->sysname, "Linux", 65);
        c_strcpy_lim(u->nodename, "localhost", 65);
        c_strcpy_lim(u->release, g_kernel_rel, 65);
        c_strcpy_lim(u->version, "#1 SMP PREEMPT Wed Aug 9 10:22:31 UTC 2023", 65);
        c_strcpy_lim(u->machine, "aarch64", 65);
        u->domainname[0] = '\0';
    }
    return rc;
}

__attribute__((visibility("default")))
int access(const char *path, int mode) {
    resolve_all();
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        if (is_selinux_enforce(path)) return (mode & 2) ? -1 : 0;
    }
    return o_access ? o_access(path, mode) : -1;
}

__attribute__((visibility("default")))
int faccessat(int dirfd, const char *path, int mode, int flags) {
    resolve_all();
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        if (is_selinux_enforce(path)) return (mode & 2) ? -1 : 0;
    }
    return o_faccessat ? o_faccessat(dirfd, path, mode, flags) : -1;
}

#define STAT_HOOK(fn, orig_fn) \
__attribute__((visibility("default"))) \
int fn(const char *path, void *buf) { \
    resolve_all(); \
    if (g_app_active && !g_in_hook) { \
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; } \
        if (is_selinux_enforce(path) && orig_fn) return orig_fn("/proc/version", buf); \
    } \
    return orig_fn ? orig_fn(path, buf) : -1; \
}
STAT_HOOK(stat, o_stat)
STAT_HOOK(stat64, o_stat64)
STAT_HOOK(lstat, o_lstat)
STAT_HOOK(lstat64, o_lstat64)

__attribute__((visibility("default")))
int fstatat(int dirfd, const char *path, void *buf, int flags) {
    resolve_all();
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        if (is_selinux_enforce(path) && o_fstatat) return o_fstatat(dirfd, "/proc/version", buf, flags);
    }
    return o_fstatat ? o_fstatat(dirfd, path, buf, flags) : -1;
}

__attribute__((visibility("default")))
int fstatat64(int dirfd, const char *path, void *buf, int flags) {
    resolve_all();
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        if (is_selinux_enforce(path) && o_fstatat64) return o_fstatat64(dirfd, "/proc/version", buf, flags);
    }
    return o_fstatat64 ? o_fstatat64(dirfd, path, buf, flags) : -1;
}

__attribute__((visibility("default")))
void *opendir(const char *name) {
    resolve_all();
    if (g_app_active && !g_in_hook && is_hidden_path(name)) {
        *__errno() = ENOENT;
        return (void *)0;
    }
    return o_opendir ? o_opendir(name) : (void *)0;
}

__attribute__((visibility("default")))
isize_t readlink(const char *path, char *buf, usize_t bufsiz) {
    resolve_all();
    if (g_app_active && !g_in_hook && is_hidden_path(path)) {
        *__errno() = ENOENT;
        return -1;
    }
    return o_readlink ? o_readlink(path, buf, bufsiz) : -1;
}

__attribute__((visibility("default")))
isize_t readlinkat(int dirfd, const char *path, char *buf, usize_t bufsiz) {
    resolve_all();
    if (g_app_active && !g_in_hook && is_hidden_path(path)) {
        *__errno() = ENOENT;
        return -1;
    }
    return o_readlinkat ? o_readlinkat(dirfd, path, buf, bufsiz) : -1;
}

__attribute__((visibility("default")))
int openat(int dirfd, const char *path, int flags, ...) {
    resolve_all();
    unsigned int mode = 0;
    if (flags & O_CREAT) {
        __builtin_va_list ap;
        __builtin_va_start(ap, flags);
        mode = __builtin_va_arg(ap, unsigned int);
        __builtin_va_end(ap);
    }
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        g_in_hook = 1;
        int rfd = redirect_proc_path(path);
        g_in_hook = 0;
        if (rfd != -99) return rfd;
    }
    return o_openat ? o_openat(dirfd, path, flags, mode) : -1;
}

__attribute__((visibility("default")))
int openat64(int dirfd, const char *path, int flags, ...) {
    resolve_all();
    unsigned int mode = 0;
    if (flags & O_CREAT) {
        __builtin_va_list ap;
        __builtin_va_start(ap, flags);
        mode = __builtin_va_arg(ap, unsigned int);
        __builtin_va_end(ap);
    }
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        g_in_hook = 1;
        int rfd = redirect_proc_path(path);
        g_in_hook = 0;
        if (rfd != -99) return rfd;
    }
    return (o_openat64 ? o_openat64 : o_openat)(dirfd, path, flags, mode);
}

__attribute__((visibility("default")))
int open(const char *path, int flags, ...) {
    resolve_all();
    unsigned int mode = 0;
    if (flags & O_CREAT) {
        __builtin_va_list ap;
        __builtin_va_start(ap, flags);
        mode = __builtin_va_arg(ap, unsigned int);
        __builtin_va_end(ap);
    }
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        g_in_hook = 1;
        int rfd = redirect_proc_path(path);
        g_in_hook = 0;
        if (rfd != -99) return rfd;
    }
    return o_open ? o_open(path, flags, mode) : -1;
}

__attribute__((visibility("default")))
int open64(const char *path, int flags, ...) {
    resolve_all();
    unsigned int mode = 0;
    if (flags & O_CREAT) {
        __builtin_va_list ap;
        __builtin_va_start(ap, flags);
        mode = __builtin_va_arg(ap, unsigned int);
        __builtin_va_end(ap);
    }
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        g_in_hook = 1;
        int rfd = redirect_proc_path(path);
        g_in_hook = 0;
        if (rfd != -99) return rfd;
    }
    return (o_open64 ? o_open64 : o_open)(path, flags, mode);
}

__attribute__((visibility("default")))
int __open_2(const char *path, int flags) {
    resolve_all();
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        g_in_hook = 1;
        int rfd = redirect_proc_path(path);
        g_in_hook = 0;
        if (rfd != -99) return rfd;
    }
    return o___open_2 ? o___open_2(path, flags) : (o_open ? o_open(path, flags, 0) : -1);
}

__attribute__((visibility("default")))
int __openat_2(int dirfd, const char *path, int flags) {
    resolve_all();
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return -1; }
        g_in_hook = 1;
        int rfd = redirect_proc_path(path);
        g_in_hook = 0;
        if (rfd != -99) return rfd;
    }
    return o___openat_2 ? o___openat_2(dirfd, path, flags) : (o_openat ? o_openat(dirfd, path, flags, 0) : -1);
}

__attribute__((visibility("default")))
void *fopen(const char *path, const char *mode) {
    resolve_all();
    if (g_app_active && !g_in_hook) {
        if (is_hidden_path(path)) { *__errno() = ENOENT; return (void *)0; }
        g_in_hook = 1;
        int rfd = redirect_proc_path(path);
        g_in_hook = 0;
        if (rfd >= 0 && o_fdopen) return o_fdopen(rfd, mode);
        if (rfd >= 0 && o_close) o_close(rfd);
    }
    return o_fopen ? o_fopen(path, mode) : (void *)0;
}

/* --------------------------------------------------------------------------
 * System Property Spoofing (read-time inside uid >= 10000)
 * -------------------------------------------------------------------------- */
typedef struct { char key[64]; char val[96]; int hide; } fake_prop_t;
static fake_prop_t g_fake_props[] = {
    {"ro.debuggable", "0", 0},
    {"ro.secure", "1", 0},
    {"ro.adb.secure", "1", 0},
    {"ro.build.selinux", "1", 0},
    {"ro.boot.verifiedbootstate", "green", 0},
    {"ro.boot.flash.locked", "1", 0},
    {"ro.boot.veritymode", "enforcing", 0},
    {"ro.zygote", "zygote64_32", 0},
    {"ro.product.cpu.abi", "arm64-v8a", 0},
    {"ro.product.cpu.abi2", "armeabi-v7a", 0},
    {"ro.product.cpu.abilist", "arm64-v8a,armeabi-v7a,armeabi", 0},
    {"ro.product.cpu.abilist64", "arm64-v8a", 0},
    {"ro.product.cpu.abilist32", "armeabi-v7a,armeabi", 0},
    {"ro.vendor.product.cpu.abilist", "arm64-v8a,armeabi-v7a,armeabi", 0},
    {"ro.vendor.product.cpu.abilist64", "arm64-v8a", 0},
    {"ro.vendor.product.cpu.abilist32", "armeabi-v7a,armeabi", 0},
    {"ro.system.product.cpu.abilist", "arm64-v8a,armeabi-v7a,armeabi", 0},
    {"ro.system.product.cpu.abilist64", "arm64-v8a", 0},
    {"ro.system.product.cpu.abilist32", "armeabi-v7a,armeabi", 0},
    {"ro.hardware.vulkan", "mali", 0},
    {"ro.dalvik.vm.native.bridge", "", 1},
    {"ro.enable.native.bridge.exec", "", 1},
    {"ro.radio.noril", "", 1},
    {"ro.boot.qemu", "", 1},
    {"ro.kernel.qemu", "", 1},
    {"init.svc.magiskd", "", 1},
    {"persist.adb.wifi.guid", "", 1},
};
#define NUM_FAKE_PROPS (sizeof(g_fake_props) / sizeof(g_fake_props[0]))

static void set_fake_prop(const char *key, const char *val) {
    if (!key || !val || !*val) return;
    for (usize_t i = 0; i < NUM_FAKE_PROPS; i++) {
        if (c_streq(key, g_fake_props[i].key)) {
            c_strcpy_lim(g_fake_props[i].val, val, sizeof(g_fake_props[i].val));
            return;
        }
    }
}

static const fake_prop_t *lookup_fake_prop(const char *name) {
    if (!name) return 0;
    if (c_startswith(name, "ro.boot.redroid") || c_startswith(name, "ro.redroid")
        || c_startswith(name, "ro.dalvik.vm.isa.") || c_startswith(name, "dalvik.vm.isa.x86")) {
        static const fake_prop_t hidden = {"", "", 1};
        return &hidden;
    }
    for (usize_t i = 0; i < NUM_FAKE_PROPS; i++) {
        if (c_streq(name, g_fake_props[i].key)) return &g_fake_props[i];
    }
    return 0;
}

__attribute__((visibility("default")))
int __system_property_get(const char *name, char *value) {
    resolve_all();
    if (g_app_active) {
        const fake_prop_t *fp = lookup_fake_prop(name);
        if (fp) {
            if (fp->hide) { if (value) value[0] = '\0'; return 0; }
            c_strcpy_lim(value, fp->val, 92);
            return (int)c_strlen(value);
        }
    }
    return o_prop_get ? o_prop_get(name, value) : 0;
}

__attribute__((visibility("default")))
const void *__system_property_find(const char *name) {
    resolve_all();
    if (g_app_active) {
        const fake_prop_t *fp = lookup_fake_prop(name);
        if (fp) return fp->hide ? (const void *)0 : (const void *)fp;
    }
    return o_prop_find ? o_prop_find(name) : (const void *)0;
}

__attribute__((visibility("default")))
void __system_property_read_callback(
    const void *pi,
    void (*callback)(void *, const char *, const char *, unsigned int),
    void *cookie)
{
    resolve_all();
    if (g_app_active && pi >= (const void *)&g_fake_props[0]
        && pi < (const void *)&g_fake_props[NUM_FAKE_PROPS]) {
        const fake_prop_t *fp = (const fake_prop_t *)pi;
        if (callback) callback(cookie, fp->key, fp->val, 1);
        return;
    }
    if (o_prop_read_cb) o_prop_read_cb(pi, callback, cookie);
}

/* --------------------------------------------------------------------------
 * OpenGL ES / EGL GPU Identity Spoofing
 * -------------------------------------------------------------------------- */
static void resolve_gl(void) {
    if (!o_glGetString || !o_glGetIntegerv) {
        void *hgl = dlopen("libGLESv2.so", 1);
        if (hgl) {
            if (!o_glGetString) o_glGetString = dlsym(hgl, "glGetString");
            if (!o_glGetStringi) o_glGetStringi = dlsym(hgl, "glGetStringi");
            if (!o_glGetIntegerv) o_glGetIntegerv = dlsym(hgl, "glGetIntegerv");
        }
    }
    if (!o_eglQueryString) {
        void *hegl = dlopen("libEGL.so", 1);
        if (hegl) {
            o_eglQueryString = dlsym(hegl, "eglQueryString");
            o_eglGetProcAddress = dlsym(hegl, "eglGetProcAddress");
        }
    }
}

static int ext_token_is_bad(const char *tok, usize_t len) {
    static const char *bad[] = {"INTEL", "MESA", "SWRAST", "llvmpipe", "softpipe", "VIRPIPE", "VIRGL", "ZINK"};
    for (usize_t b = 0; b < sizeof(bad) / sizeof(bad[0]); b++) {
        usize_t bl = c_strlen(bad[b]);
        if (len >= bl) {
            for (usize_t i = 0; i + bl <= len; i++) {
                int match = 1;
                for (usize_t j = 0; j < bl; j++)
                    if (tok[i + j] != bad[b][j]) { match = 0; break; }
                if (match) return 1;
            }
        }
    }
    return 0;
}

static const char *filter_ext_list(const char *src, char *buf, usize_t cap) {
    if (!src) return src;
    usize_t n = 0;
    const char *p = src;
    while (*p) {
        const char *e = p;
        while (*e && *e != ' ') e++;
        usize_t len = (usize_t)(e - p);
        if (len && !ext_token_is_bad(p, len)) {
            if (n && n < cap - 1) buf[n++] = ' ';
            if (n + len < cap - 1) { c_memcpy(buf + n, p, len); n += len; }
        }
        p = (*e) ? e + 1 : e;
    }
    buf[n] = '\0';
    return buf;
}

__attribute__((visibility("default")))
const unsigned char *glGetString(unsigned int name) {
    resolve_gl();
    if (g_app_active) {
        if (name == 0x1F00) return (const unsigned char *)g_gl_vendor;
        if (name == 0x1F01) return (const unsigned char *)g_gl_renderer;
        if (name == 0x1F02) return (const unsigned char *)g_gl_version;
        if (name == 0x1F03) {
            static char gl_ext_buf[8192];
            const unsigned char *raw = o_glGetString ? o_glGetString(name) : (const unsigned char *)0;
            return (const unsigned char *)filter_ext_list((const char *)raw, gl_ext_buf, sizeof(gl_ext_buf));
        }
        if (name == 0x8B8C) return (const unsigned char *)"OpenGL ES GLSL ES 3.20";
    }
    return o_glGetString ? o_glGetString(name) : (const unsigned char *)0;
}

__attribute__((visibility("default")))
const unsigned char *glGetStringi(unsigned int name, unsigned int index) {
    resolve_gl();
    if (g_app_active && name == 0x1F03 && o_glGetStringi) {
        if (!o_glGetIntegerv) {
            const unsigned char *sv = o_glGetStringi(name, index);
            return (sv && ext_token_is_bad((const char *)sv, c_strlen((const char *)sv))) ? (const unsigned char *)0 : sv;
        }
        int total = 0;
        o_glGetIntegerv(0x821D, &total);
        unsigned int seen = 0;
        for (int i = 0; i < total; i++) {
            const unsigned char *sv = o_glGetStringi(name, (unsigned int)i);
            if (!sv) continue;
            if (ext_token_is_bad((const char *)sv, c_strlen((const char *)sv))) continue;
            if (seen == index) return sv;
            seen++;
        }
        return (const unsigned char *)0;
    }
    return o_glGetStringi ? o_glGetStringi(name, index) : (const unsigned char *)0;
}

__attribute__((visibility("default")))
void glGetIntegerv(unsigned int pname, int *data) {
    resolve_gl();
    if (g_app_active && pname == 0x821D && data && o_glGetIntegerv && o_glGetStringi) {
        int total = 0;
        o_glGetIntegerv(pname, &total);
        int good = 0;
        for (int i = 0; i < total; i++) {
            const unsigned char *sv = o_glGetStringi(0x1F03, (unsigned int)i);
            if (sv && !ext_token_is_bad((const char *)sv, c_strlen((const char *)sv))) good++;
        }
        *data = good;
        return;
    }
    if (o_glGetIntegerv) o_glGetIntegerv(pname, data);
}

__attribute__((visibility("default")))
const char *eglQueryString(void *dpy, int name) {
    resolve_gl();
    if (g_app_active) {
        if (name == 0x3053) return g_gl_vendor;
        if (name == 0x3055) {
            static char egl_ext_buf[8192];
            const char *raw = o_eglQueryString ? o_eglQueryString(dpy, name) : (const char *)0;
            return filter_ext_list(raw, egl_ext_buf, sizeof(egl_ext_buf));
        }
    }
    return o_eglQueryString ? o_eglQueryString(dpy, name) : (const char *)0;
}

__attribute__((visibility("default")))
void *eglGetProcAddress(const char *procname) {
    resolve_gl();
    if (g_app_active && procname) {
        if (c_streq(procname, "glGetString")) return (void *)glGetString;
        if (c_streq(procname, "glGetStringi")) return (void *)glGetStringi;
        if (c_streq(procname, "glGetIntegerv")) return (void *)glGetIntegerv;
        if (c_streq(procname, "eglQueryString")) return (void *)eglQueryString;
    }
    return o_eglGetProcAddress ? o_eglGetProcAddress(procname) : (void *)0;
}

/* --------------------------------------------------------------------------
 * Hardware Sensors JNI Hooks (android.hardware.SystemSensorManager)
 * -------------------------------------------------------------------------- */
typedef struct {
    int type;
    const char *name;
    const char *vendor;
    const char *str_type;
    const char *perm;
    float res;
    float max_range;
    float power;
    int min_delay;
    int max_delay;
    int flags;
    float def_vals[4];
    int nvals;
} virt_sensor_t;

static const virt_sensor_t g_sensors[] = {
    {1,  "BMI260 Accelerometer", "Bosch", "android.sensor.accelerometer", "", 0.002395f, 78.4532f, 0.15f, 2500, 200000, 0, {0.11f, 0.28f, 9.79f, 0.0f}, 3},
    {4,  "BMI260 Gyroscope", "Bosch", "android.sensor.gyroscope", "", 0.000532f, 34.906586f, 0.55f, 2500, 200000, 0, {0.0012f, -0.0018f, 0.0009f, 0.0f}, 3},
    {2,  "AK09918C Magnetometer", "AKM", "android.sensor.magnetic_field", "", 0.15f, 4912.0f, 1.10f, 10000, 200000, 0, {18.4f, -31.2f, -41.6f, 0.0f}, 3},
    {5,  "TCS3701 Light Sensor", "AMS", "android.sensor.light", "", 1.0f, 60000.0f, 0.10f, 0, 0, 2, {310.0f, 0.0f, 0.0f, 0.0f}, 1},
    {8,  "TCS3701 Proximity Sensor", "AMS", "android.sensor.proximity", "", 1.0f, 5.0f, 0.75f, 0, 0, 3, {5.0f, 0.0f, 0.0f, 0.0f}, 1},
    {9,  "Gravity Sensor", "AOSP", "android.sensor.gravity", "", 0.002395f, 78.4532f, 0.70f, 2500, 200000, 0, {0.11f, 0.28f, 9.79f, 0.0f}, 3},
    {10, "Linear Acceleration Sensor", "AOSP", "android.sensor.linear_acceleration", "", 0.002395f, 78.4532f, 0.70f, 2500, 200000, 0, {0.01f, -0.02f, 0.01f, 0.0f}, 3},
    {11, "Rotation Vector Sensor", "AOSP", "android.sensor.rotation_vector", "", 0.0001f, 1.0f, 0.80f, 2500, 200000, 0, {0.01f, 0.02f, 0.0f, 0.999f}, 4},
};
#define NUM_SENSORS ((int)(sizeof(g_sensors) / sizeof(g_sensors[0])))

static jobject g_last_eq_weak = 0;
static unsigned int g_sensor_seq = 0;

static void dispatch_sensor_sample(JNIEnv *env, int handle, int idx) {
    if (!g_last_eq_weak || idx < 0 || idx >= NUM_SENSORS) return;
    jclass (*f_GetObjectClass)(JNIEnv *, jobject) = JNI_FN(env, 31);
    jmethodID (*f_GetMethodID)(JNIEnv *, jclass, const char *, const char *) = JNI_FN(env, 33);
    jobject (*f_CallObjectMethod)(JNIEnv *, jobject, jmethodID, ...) = JNI_FN(env, 34);
    void (*f_CallVoidMethod)(JNIEnv *, jobject, jmethodID, ...) = JNI_FN(env, 61);
    jfloatArray (*f_NewFloatArray)(JNIEnv *, jint) = JNI_FN(env, 181);
    void (*f_SetFloatArrayRegion)(JNIEnv *, jfloatArray, jint, jint, const jfloat *) = JNI_FN(env, 213);
    void (*f_DeleteLocalRef)(JNIEnv *, jobject) = JNI_FN(env, 23);
    void (*f_ExceptionClear)(JNIEnv *) = JNI_FN(env, 17);

    jclass wc = f_GetObjectClass(env, g_last_eq_weak);
    jmethodID gm = wc ? f_GetMethodID(env, wc, "get", "()Ljava/lang/Object;") : 0;
    jobject eq = gm ? f_CallObjectMethod(env, g_last_eq_weak, gm) : 0;
    if (eq) {
        jclass eqc = f_GetObjectClass(env, eq);
        jmethodID dm = eqc ? f_GetMethodID(env, eqc, "dispatchSensorEvent", "(I[FIJ)V") : 0;
        if (dm) {
            jfloatArray arr = f_NewFloatArray(env, 16);
            if (arr) {
                float vals[4];
                unsigned int s = ++g_sensor_seq;
                float j = (float)((int)(s % 7) - 3) * 0.004f;
                for (int k = 0; k < g_sensors[idx].nvals; k++) {
                    vals[k] = g_sensors[idx].def_vals[k] + (k < 3 && g_sensors[idx].type != 8 && g_sensors[idx].type != 5 ? j : 0.0f);
                }
                jlong ts = 1000000000LL + ((jlong)s * 16666667LL);
                f_SetFloatArrayRegion(env, arr, 0, g_sensors[idx].nvals, vals);
                f_CallVoidMethod(env, eq, dm, (jint)handle, arr, (jint)3, ts);
                f_DeleteLocalRef(env, arr);
            }
        }
        if (eqc) f_DeleteLocalRef(env, eqc);
        f_DeleteLocalRef(env, eq);
    }
    if (wc) f_DeleteLocalRef(env, wc);
    f_ExceptionClear(env);
}

static jlong jni_sensor_create(JNIEnv *env, jclass cls, jstring opPkg) {
    (void)env; (void)cls; (void)opPkg;
    return 1LL;
}

static jboolean jni_sensor_get_at_index(JNIEnv *env, jclass cls, jlong mgr, jobject sensor, jint index) {
    (void)cls; (void)mgr;
    if (!sensor || index < 0 || index >= NUM_SENSORS) return 0;
    const virt_sensor_t *s = &g_sensors[index];

    jclass (*f_GetObjectClass)(JNIEnv *, jobject) = JNI_FN(env, 31);
    jfieldID (*f_GetFieldID)(JNIEnv *, jclass, const char *, const char *) = JNI_FN(env, 94);
    void (*f_SetObjectField)(JNIEnv *, jobject, jfieldID, jobject) = JNI_FN(env, 104);
    void (*f_SetIntField)(JNIEnv *, jobject, jfieldID, jint) = JNI_FN(env, 109);
    void (*f_SetFloatField)(JNIEnv *, jobject, jfieldID, jfloat) = JNI_FN(env, 111);
    jstring (*f_NewStringUTF)(JNIEnv *, const char *) = JNI_FN(env, 167);
    void (*f_DeleteLocalRef)(JNIEnv *, jobject) = JNI_FN(env, 23);
    void (*f_ExceptionClear)(JNIEnv *) = JNI_FN(env, 17);

    jclass sc = f_GetObjectClass(env, sensor);
    if (!sc) { f_ExceptionClear(env); return 0; }

    jfieldID fid;
    jstring js;
    if ((fid = f_GetFieldID(env, sc, "mName", "Ljava/lang/String;"))) {
        js = f_NewStringUTF(env, s->name); f_SetObjectField(env, sensor, fid, js); f_DeleteLocalRef(env, js);
    }
    if ((fid = f_GetFieldID(env, sc, "mVendor", "Ljava/lang/String;"))) {
        js = f_NewStringUTF(env, s->vendor); f_SetObjectField(env, sensor, fid, js); f_DeleteLocalRef(env, js);
    }
    if ((fid = f_GetFieldID(env, sc, "mStringType", "Ljava/lang/String;"))) {
        js = f_NewStringUTF(env, s->str_type); f_SetObjectField(env, sensor, fid, js); f_DeleteLocalRef(env, js);
    }
    if ((fid = f_GetFieldID(env, sc, "mRequiredPermission", "Ljava/lang/String;"))) {
        js = f_NewStringUTF(env, s->perm); f_SetObjectField(env, sensor, fid, js); f_DeleteLocalRef(env, js);
    }
    if ((fid = f_GetFieldID(env, sc, "mType", "I"))) f_SetIntField(env, sensor, fid, s->type);
    if ((fid = f_GetFieldID(env, sc, "mHandle", "I"))) f_SetIntField(env, sensor, fid, index + 1);
    if ((fid = f_GetFieldID(env, sc, "mId", "I"))) f_SetIntField(env, sensor, fid, index + 1);
    if ((fid = f_GetFieldID(env, sc, "mVersion", "I"))) f_SetIntField(env, sensor, fid, 1);
    if ((fid = f_GetFieldID(env, sc, "mMinDelay", "I"))) f_SetIntField(env, sensor, fid, s->min_delay);
    if ((fid = f_GetFieldID(env, sc, "mMaxDelay", "I"))) f_SetIntField(env, sensor, fid, s->max_delay);
    if ((fid = f_GetFieldID(env, sc, "mFlags", "I"))) f_SetIntField(env, sensor, fid, s->flags);
    if ((fid = f_GetFieldID(env, sc, "mFifoReservedEventCount", "I"))) f_SetIntField(env, sensor, fid, 300);
    if ((fid = f_GetFieldID(env, sc, "mFifoMaxEventCount", "I"))) f_SetIntField(env, sensor, fid, 4096);
    if ((fid = f_GetFieldID(env, sc, "mResolution", "F"))) f_SetFloatField(env, sensor, fid, s->res);
    if ((fid = f_GetFieldID(env, sc, "mMaxRange", "F"))) f_SetFloatField(env, sensor, fid, s->max_range);
    if ((fid = f_GetFieldID(env, sc, "mPower", "F"))) f_SetFloatField(env, sensor, fid, s->power);
    f_ExceptionClear(env);
    f_DeleteLocalRef(env, sc);
    return 1;
}

static jlong jni_eq_init(JNIEnv *env, jobject thiz, jlong mgr, jobject weakRef, jobject mq,
                         jstring pkg, jint mode, jstring attr, jstring opPkg) {
    (void)thiz; (void)mgr; (void)mq; (void)pkg; (void)mode; (void)attr; (void)opPkg;
    if (weakRef && !g_last_eq_weak) {
        jobject (*f_NewGlobalRef)(JNIEnv *, jobject) = JNI_FN(env, 21);
        g_last_eq_weak = f_NewGlobalRef(env, weakRef);
    }
    return 1LL;
}

static jint jni_eq_enable(JNIEnv *env, jclass cls, jlong ptr, jint handle, jint rateUs, jint maxBatch) {
    (void)cls; (void)ptr; (void)rateUs; (void)maxBatch;
    dispatch_sensor_sample(env, handle, handle - 1);
    return 0;
}

static jint jni_eq_disable(JNIEnv *env, jclass cls, jlong ptr, jint handle) {
    (void)env; (void)cls; (void)ptr; (void)handle;
    return 0;
}
static jint jni_eq_flush(JNIEnv *env, jclass cls, jlong ptr) {
    (void)cls; (void)ptr;
    dispatch_sensor_sample(env, 1, 0);
    return 0;
}
static void jni_eq_destroy(JNIEnv *env, jclass cls, jlong ptr) {
    (void)env; (void)cls; (void)ptr;
}

static void init_java_realism(void) {
    jint (*get_vms)(JavaVM **, jint, jint *) = 0;
#if defined(__x86_64__)
    get_vms = dlsym((void *)0, "JNI_GetCreatedJavaVMs");
#else
    get_vms = dlsym((void *)-1L, "JNI_GetCreatedJavaVMs");
#endif
    if (!get_vms) {
        void *hart = dlopen("libart.so", 4 | 1);
        if (!hart) hart = dlopen("/apex/com.android.art/lib64/libart.so", 4 | 1);
        if (!hart) hart = dlopen("/apex/com.android.art/lib/libart.so", 4 | 1);
        if (hart) get_vms = dlsym(hart, "JNI_GetCreatedJavaVMs");
    }
    if (!get_vms) {
    /* log suppressed: IG_REALISM quiet */
        return;
    }
    JavaVM *vm = 0;
    jint nvms = 0;
    if (get_vms(&vm, 1, &nvms) != JNI_OK || !vm || nvms < 1) {
    /* log suppressed: IG_REALISM quiet */
        return;
    }

    jint (*f_GetEnv)(JavaVM *, void **, jint) = JNI_FN(vm, 6);
    JNIEnv *env = 0;
    if (f_GetEnv(vm, (void **)&env, JNI_VERSION_1_6) != JNI_OK || !env) {
    /* log suppressed: IG_REALISM quiet */
        return;
    }

    jclass (*f_FindClass)(JNIEnv *, const char *) = JNI_FN(env, 6);
    jobject (*f_ExceptionOccurred)(JNIEnv *) = JNI_FN(env, 15);
    void (*f_ExceptionDescribe)(JNIEnv *) = JNI_FN(env, 16);
    void (*f_ExceptionClear)(JNIEnv *) = JNI_FN(env, 17);
    void (*f_DeleteLocalRef)(JNIEnv *, jobject) = JNI_FN(env, 23);
    jmethodID (*f_GetMethodID)(JNIEnv *, jclass, const char *, const char *) = JNI_FN(env, 33);
    jobject (*f_NewObject)(JNIEnv *, jclass, jmethodID, ...) = JNI_FN(env, 28);
    jobject (*f_CallObjectMethod)(JNIEnv *, jobject, jmethodID, ...) = JNI_FN(env, 34);
    jmethodID (*f_GetStaticMethodID)(JNIEnv *, jclass, const char *, const char *) = JNI_FN(env, 113);
    jobject (*f_CallStaticObjectMethod)(JNIEnv *, jclass, jmethodID, ...) = JNI_FN(env, 114);
    void (*f_CallStaticVoidMethod)(JNIEnv *, jclass, jmethodID, ...) = JNI_FN(env, 141);
    jstring (*f_NewStringUTF)(JNIEnv *, const char *) = JNI_FN(env, 167);
    jint (*f_RegisterNatives)(JNIEnv *, jclass, const JNINativeMethod *, jint) = JNI_FN(env, 215);
    jobject (*f_NewDirectByteBuffer)(JNIEnv *, void *, jlong) = JNI_FN(env, 229);

    /* 1. Override SystemSensorManager native methods */
    jint reg_sm = -1, reg_eq = -1;
    jclass smc = f_FindClass(env, "android/hardware/SystemSensorManager");
    if (smc) {
        JNINativeMethod smm[] = {
            {"nativeCreate", "(Ljava/lang/String;)J", (void *)jni_sensor_create},
            {"nativeGetSensorAtIndex", "(JLandroid/hardware/Sensor;I)Z", (void *)jni_sensor_get_at_index},
        };
        reg_sm = f_RegisterNatives(env, smc, smm, 2);
        f_DeleteLocalRef(env, smc);
    }
    if (f_ExceptionOccurred(env)) { f_ExceptionDescribe(env); f_ExceptionClear(env); }

    jclass eqc = f_FindClass(env, "android/hardware/SystemSensorManager$BaseEventQueue");
    if (eqc) {
        JNINativeMethod eqm[] = {
            {"nativeInitBaseEventQueue", "(JLjava/lang/ref/WeakReference;Landroid/os/MessageQueue;Ljava/lang/String;ILjava/lang/String;Ljava/lang/String;)J", (void *)jni_eq_init},
            {"nativeEnableSensor", "(JIII)I", (void *)jni_eq_enable},
            {"nativeDisableSensor", "(JI)I", (void *)jni_eq_disable},
            {"nativeFlushSensor", "(J)I", (void *)jni_eq_flush},
            {"nativeDestroySensorEventQueue", "(J)V", (void *)jni_eq_destroy},
        };
        reg_eq = f_RegisterNatives(env, eqc, eqm, 5);
        f_DeleteLocalRef(env, eqc);
    }
    if (f_ExceptionOccurred(env)) { f_ExceptionDescribe(env); f_ExceptionClear(env); }

    /* 2. Load ig_realism.dex in-memory via InMemoryDexClassLoader and run Hooks.init(cfg) */
    int dex_ok = 0;
    if (o_openat && o_read && o_close && f_NewDirectByteBuffer) {
        static unsigned char dex_buf[65536];
        int fd = o_openat(AT_FDCWD, "/data/.realism/realism.dex", O_RDONLY, 0);
        if (fd >= 0) {
            usize_t dlen = 0;
            while (dlen < sizeof(dex_buf)) {
                isize_t r = o_read(fd, dex_buf + dlen, sizeof(dex_buf) - dlen);
                if (r <= 0) break;
                dlen += (usize_t)r;
            }
            o_close(fd);
            if (dlen > 32) {
                jobject jbb = f_NewDirectByteBuffer(env, dex_buf, (jlong)dlen);
                jclass clCls = f_FindClass(env, "java/lang/ClassLoader");
                jmethodID gsc = clCls ? f_GetStaticMethodID(env, clCls, "getSystemClassLoader", "()Ljava/lang/ClassLoader;") : 0;
                jobject parentCl = gsc ? f_CallStaticObjectMethod(env, clCls, gsc) : 0;
                jclass imCls = f_FindClass(env, "dalvik/system/InMemoryDexClassLoader");
                jmethodID imInit = imCls ? f_GetMethodID(env, imCls, "<init>", "(Ljava/nio/ByteBuffer;Ljava/lang/ClassLoader;)V") : 0;
                jobject myCl = (imInit && jbb) ? f_NewObject(env, imCls, imInit, jbb, parentCl) : 0;
                if (myCl && imCls) {
                    jmethodID loadCls = f_GetMethodID(env, imCls, "loadClass", "(Ljava/lang/String;)Ljava/lang/Class;");
                    jstring hName = f_NewStringUTF(env, "com.igrealism.IgRealismHooks");
                    jclass hooksCls = loadCls ? (jclass)f_CallObjectMethod(env, myCl, loadCls, hName) : 0;
                    if (hooksCls) {
                        jmethodID initM = f_GetStaticMethodID(env, hooksCls, "init", "(Ljava/lang/String;)V");
                        jstring jcfg = f_NewStringUTF(env, g_cfg_raw);
                        if (initM && jcfg) {
                            f_CallStaticVoidMethod(env, hooksCls, initM, jcfg);
                            dex_ok = 1;
                        }
                        if (jcfg) f_DeleteLocalRef(env, jcfg);
                        f_DeleteLocalRef(env, hooksCls);
                    }
                    if (hName) f_DeleteLocalRef(env, hName);
                    f_DeleteLocalRef(env, myCl);
                }
                if (imCls) f_DeleteLocalRef(env, imCls);
                if (parentCl) f_DeleteLocalRef(env, parentCl);
                if (clCls) f_DeleteLocalRef(env, clCls);
                if (jbb) f_DeleteLocalRef(env, jbb);
            }
        } else {
    /* log suppressed: IG_REALISM quiet */
        }
    }
    if (f_ExceptionOccurred(env)) { f_ExceptionDescribe(env); f_ExceptionClear(env); }
    /* log suppressed: IG_REALISM quiet */
}

__attribute__((constructor))
static void ig_ctor(void) {
    /* Wipe LD_PRELOAD immediately so neither zygote nor any child sees it in environ */
    if (environ) {
        for (int i = 0; environ[i]; i++) {
            if (c_startswith(environ[i], "LD_PRELOAD=")) {
                char *p = environ[i];
                while (*p) *p++ = '\0';
                for (int j = i; environ[j]; j++) environ[j] = environ[j + 1];
                i--;
            }
        }
    }
    resolve_all();
}

__attribute__((visibility("default")))
int setresuid(uid_t_a ruid, uid_t_a euid, uid_t_a suid) {
    resolve_all();
    int rc = o_setresuid ? o_setresuid(ruid, euid, suid) : 0;
    if (rc == 0 && ruid >= 10000 && !g_app_active) {
        load_config_file();
        set_fake_prop("ro.hardware.vulkan", g_egl_drv);
        g_app_active = 1;
        init_java_realism();
    /* log suppressed: IG_REALISM quiet */
    }
    return rc;
}
