#!/usr/bin/env python3
"""Build emu/native/bin artifacts: app_process{64,32}_wrap, librealism{64,32}.so, realism.dex."""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BIN_DIR = os.path.join(HERE, "bin")
BUILD_TMP = os.path.join("/tmp", "ig_realism_build")

LIBC_SYMS = [
    "setresuid", "environ",
    "open", "open64", "openat", "openat64", "__open_2", "__openat_2",
    "fopen", "fdopen", "read", "write", "lseek", "close",
    "stat", "stat64", "lstat", "lstat64", "fstatat", "fstatat64",
    "access", "faccessat", "opendir", "readlink", "readlinkat", "uname",
    "__errno",
    "__system_property_get", "__system_property_find", "__system_property_read_callback",
]
LIBDL_SYMS = ["dlopen", "dlsym"]
LIBLOG_SYMS = ["__android_log_print"]


def _make_stub(arch: str, soname: str, syms: list[str], out_path: str) -> None:
    body = "\n".join(
        "void *environ;" if s == "environ" else f"void {s}(void) {{}}"
        for s in syms
    ) + "\n"
    subprocess.run(
        [
            "gcc", arch, "-nostdlib", "-ffreestanding", "-shared", "-fPIC", "-fno-builtin",
            f"-Wl,-soname,{soname}", "-x", "c", "-", "-o", out_path,
        ],
        input=body, text=True, check=True,
    )


def build_native() -> None:
    os.makedirs(BIN_DIR, exist_ok=True)
    wrap_src = os.path.join(HERE, "app_process_wrap.c")
    lib_src = os.path.join(HERE, "realism_engine.c")

    for arch, bits in [("-m64", "64"), ("-m32", "32")]:
        stub_dir = os.path.join(BUILD_TMP, "stubs", bits)
        os.makedirs(stub_dir, exist_ok=True)
        _make_stub(arch, "libc.so", LIBC_SYMS, os.path.join(stub_dir, "libc.so"))
        _make_stub(arch, "libdl.so", LIBDL_SYMS, os.path.join(stub_dir, "libdl.so"))
        _make_stub(arch, "liblog.so", LIBLOG_SYMS, os.path.join(stub_dir, "liblog.so"))

        wrap_out = os.path.join(BIN_DIR, f"app_process{bits}_wrap")
        subprocess.run(
            [
                "gcc", arch, "-O2", "-nostdlib", "-static", "-no-pie",
                "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
                wrap_src, "-o", wrap_out,
            ],
            check=True,
        )

        lib_out = os.path.join(BIN_DIR, f"librealism{bits}.so")
        subprocess.run(
            [
                "gcc", arch, "-O2", "-nostdlib", "-shared", "-fPIC",
                "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
                "-Wl,--no-undefined",
                lib_src, f"-L{stub_dir}", "-lc", "-ldl", "-llog",
                "-o", lib_out,
            ],
            check=True,
        )
        print(f"built {os.path.basename(wrap_out)} ({os.path.getsize(wrap_out)} B), "
              f"{os.path.basename(lib_out)} ({os.path.getsize(lib_out)} B)")


def build_dex() -> None:
    r8_jar = os.environ.get("R8_JAR", "/tmp/r8/r8.jar")
    if not os.path.exists(r8_jar):
        raise FileNotFoundError(f"R8 jar not found at {r8_jar}")
    cls_dir = os.path.join(BUILD_TMP, "classes")
    dex_dir = os.path.join(BUILD_TMP, "dex")
    shutil.rmtree(cls_dir, ignore_errors=True)
    shutil.rmtree(dex_dir, ignore_errors=True)
    os.makedirs(cls_dir, exist_ok=True)
    os.makedirs(dex_dir, exist_ok=True)

    java_src = os.path.join(HERE, "IgRealismHooks.java")
    subprocess.run(
        ["javac", "--release", "11", "-d", cls_dir, java_src],
        check=True,
    )
    class_files = []
    for root, _, files in os.walk(cls_dir):
        for fn in files:
            if fn.endswith(".class"):
                class_files.append(os.path.join(root, fn))
    subprocess.run(
        ["java", "-cp", r8_jar, "com.android.tools.r8.D8", "--min-api", "26", "--output", dex_dir, *class_files],
        check=True,
    )
    dex_src = os.path.join(dex_dir, "classes.dex")
    dex_dst = os.path.join(BIN_DIR, "realism.dex")
    shutil.copy2(dex_src, dex_dst)
    print(f"built realism.dex ({os.path.getsize(dex_dst)} B)")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode in ("all", "native"):
        build_native()
    if mode in ("all", "dex"):
        build_dex()
