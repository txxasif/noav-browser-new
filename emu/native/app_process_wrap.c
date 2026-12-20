/* Tiny freestanding --zygote-only preload wrapper for Redroid app_process.
 * Only injects LD_PRELOAD when invoked with --zygote; CLI invocations
 * (am, pm, wm, cmd, etc.) pass straight through untouched.
 */
static int streq(const char *a, const char *b) {
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}

static int starts_with(const char *s, const char *p) {
    while (*p) { if (*s++ != *p++) return 0; }
    return 1;
}

#if defined(__x86_64__)
static long sys_execve(const char *path, char *const argv[], char *const envp[]) {
    long ret;
    __asm__ volatile("syscall"
        : "=a"(ret)
        : "a"(59L), "D"(path), "S"(argv), "d"(envp)
        : "rcx", "r11", "memory");
    return ret;
}
__attribute__((noreturn))
static void sys_exit(int code) {
    __asm__ volatile("syscall" : : "a"(60L), "D"((long)code) : "memory");
    __builtin_unreachable();
}
#define ORIG_BIN "/data/.realism/bin/app_process64.orig"
#define PRELOAD_ENV "LD_PRELOAD=/data/.realism/librealism64.so"
#else
static long sys_execve(const char *path, char *const argv[], char *const envp[]) {
    long ret;
    __asm__ volatile("int $0x80"
        : "=a"(ret)
        : "a"(11), "b"(path), "c"(argv), "d"(envp)
        : "memory");
    return ret;
}
__attribute__((noreturn))
static void sys_exit(int code) {
    __asm__ volatile("int $0x80" : : "a"(1), "b"(code) : "memory");
    __builtin_unreachable();
}
#define ORIG_BIN "/data/.realism/bin/app_process32.orig"
#define PRELOAD_ENV "LD_PRELOAD=/data/.realism/librealism32.so"
#endif

void __attribute__((used)) run_main(long *sp) {
    long argc = *sp;
    char **argv = (char **)(sp + 1);
    char **envp = argv + argc + 1;

    int is_zygote = 0;
    for (long i = 1; i < argc && argv[i]; i++) {
        if (streq(argv[i], "--zygote")) {
            is_zygote = 1;
            break;
        }
    }
    if (!is_zygote) {
        sys_execve(ORIG_BIN, argv, envp);
        sys_exit(127);
    }

    char *new_env[128];
    int n = 0;
    for (int i = 0; envp[i] && n < 126; i++) {
        if (starts_with(envp[i], "LD_PRELOAD=")) continue;
        new_env[n++] = envp[i];
    }
    new_env[n++] = PRELOAD_ENV;
    new_env[n] = (char *)0;
    sys_execve(ORIG_BIN, argv, new_env);
    sys_exit(127);
}

#if defined(__x86_64__)
__asm__(
    ".globl _start\n"
    "_start:\n"
    "  movq %rsp, %rdi\n"
    "  andq $-16, %rsp\n"
    "  call run_main\n"
);
#else
__asm__(
    ".globl _start\n"
    "_start:\n"
    "  movl %esp, %eax\n"
    "  andl $-16, %esp\n"
    "  subl $12, %esp\n"
    "  pushl %eax\n"
    "  call run_main\n"
);
#endif
