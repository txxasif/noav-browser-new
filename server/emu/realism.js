'use strict';
// realism.js — the dashboard half of emu/realism.py.
//
// Props decide what `android.os.Build` says. They do not change the host
// kernel string in /proc/version, the Intel CPU in /proc/cpuinfo, the absence
// of wlan0, a 30 Hz display mode or a 6-hex hostname — all of which a
// device-fingerprinting SDK reads without touching the framework.
//
// Every function here is idempotent and never throws: a failed bind mount must
// not stop a container from starting.

const { execFile } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

let CATALOGUE = { socs: {} };
try {
  CATALOGUE = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'emu', 'devices.json'), 'utf8'));
} catch (e) { /* catalogue optional here: audit reports it instead */ }

const REMOTE_DIR = '/data/.realism';
const CPU_FEATURES = 'fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp asimdhp cpuid asimdrdm lrcpc dcpop asimddp';

function sh(cmd, args, opts = {}) {
  return new Promise((resolve) => {
    execFile(cmd, args, { timeout: opts.timeout || 60000, maxBuffer: 8 * 1024 * 1024, encoding: 'utf8' },
      (err, stdout, stderr) => resolve({ code: err ? (err.code || 1) : 0, out: String(stdout || ''), err: String(stderr || '') }));
  });
}

const dockerExec = (container, cmd, stdin) => new Promise((resolve) => {
  const child = execFile('docker', ['exec', '-i', container, 'sh', '-c', cmd],
    { timeout: 60000, maxBuffer: 8 * 1024 * 1024, encoding: 'utf8' },
    (err, stdout, stderr) => resolve({ code: err ? (err.code || 1) : 0, out: String(stdout || ''), err: String(stderr || '') }));
  if (stdin !== undefined) { child.stdin.end(stdin); }
});

const dockerExecBytes = (container, cmd, buf) => new Promise((resolve) => {
  const child = execFile('docker', ['exec', '-i', container, 'sh', '-c', cmd],
    { timeout: 60000, maxBuffer: 8 * 1024 * 1024, encoding: 'utf8' },
    (err, stdout, stderr) => resolve({ code: err ? (err.code || 1) : 0, out: String(stdout || ''), err: String(stderr || '') }));
  if (buf !== undefined) { child.stdin.end(buf); }
});

const adb = (serial, args, timeout = 20000) => sh('adb', ['-s', serial, ...args], { timeout });
const adbShell = (serial, cmd, timeout = 20000) => adb(serial, ['shell', cmd], timeout);

// ---------------------------------------------------------------- /proc
function cpuinfoFor(build) {
  const soc = (CATALOGUE.socs || {})[build.soc] || {};
  const cores = soc.cores || [{ part: '0xd05', variant: '0x1', count: 8 }];
  const out = [];
  let n = 0;
  for (const c of cores) {
    for (let i = 0; i < (c.count || 1); i++) {
      out.push(
        `processor\t: ${n}`, 'BogoMIPS\t: 38.40', `Features\t: ${CPU_FEATURES}`,
        'CPU implementer\t: 0x41', 'CPU architecture: 8',
        `CPU variant\t: ${c.variant || '0x1'}`, `CPU part\t: ${c.part || '0xd05'}`,
        'CPU revision\t: 1', '');
      n++;
    }
  }
  return out.join('\n') + '\n';
}

function versionFor(build) {
  const soc = (CATALOGUE.socs || {})[build.soc] || {};
  const kernel = soc.kernel || '5.10.107-android13-8-00019-g0000000000-ab9967125';
  return `Linux version ${kernel} (build-user@build-host) (Android (8508608, based on r450784e) clang version 14.0.7) #1 SMP PREEMPT Wed Aug 9 10:22:31 UTC 2023\n`;
}

const MEMINFO_SCALE_KEYS = new Set([
  'MemTotal', 'MemFree', 'MemAvailable', 'Buffers', 'Cached',
  'Active', 'Inactive', 'Shmem', 'Slab', 'SReclaimable', 'SUnreclaim',
  'AnonPages', 'Mapped', 'CommitLimit', 'Committed_AS',
]);

function meminfoFor(currentMeminfo, targetKb = 8053064) {
  const m = String(currentMeminfo || '').match(/^MemTotal:\s+(\d+)\s+kB/m);
  const hostKb = m ? parseInt(m[1], 10) : targetKb;
  const ratio = targetKb / Math.max(hostKb, 1);
  return String(currentMeminfo || '').split('\n').map((line) => {
    const km = line.trim().match(/^([A-Za-z0-9_()]+):\s+(\d+)\s+kB$/);
    if (km && MEMINFO_SCALE_KEYS.has(km[1])) {
      const key = km[1];
      const val = key === 'MemTotal' ? targetKb : Math.max(1024, Math.floor(parseInt(km[2], 10) * ratio));
      return `${(key + ':').padEnd(16)}${String(val).padStart(8)} kB`;
    }
    return line;
  }).join('\n') + '\n';
}

function cmdlineFor(build, profile) {
  const b = build || {};
  const ids = (profile && profile.ids) || {};
  const bootHw = bootHwFor(b);
  const serial = String(ids.serialno || 'unknown').replace(/\s+/g, '');
  const bl = String(b.bootloader || 'unknown').replace(/\s+/g, '');
  const bb = String(b.baseband || 'unknown').replace(/\s+/g, '');
  const plat = String(b.platform || bootHw).replace(/\s+/g, '');
  return `console=ttynull androidboot.verifiedbootstate=green androidboot.flash.locked=1 androidboot.veritymode=enforcing androidboot.vbmeta.device_state=locked androidboot.warranty_bit=0 androidboot.hardware=${bootHw} androidboot.hardware.platform=${plat} androidboot.serialno=${serial} androidboot.bootloader=${bl} androidboot.baseband=${bb} buildvariant=user\n`;
}

const GPU_CONFIG_SH = `#!/system/bin/sh
# emu-gpu-drm-fallback
setup_vulkan() {
    case "$1" in
        i915) setprop ro.hardware.vulkan intel ;;
        amdgpu) setprop ro.hardware.vulkan radeon ;;
        virtio_gpu) setprop ro.hardware.vulkan virtio ;;
        v3d|vc4) setprop ro.hardware.vulkan broadcom ;;
        msm_drm) setprop ro.hardware.vulkan freedreno ;;
        panfrost) setprop ro.hardware.vulkan panfrost ;;
    esac
}

driver_for_render() {
    n="$1"
    if [ -r "/sys/kernel/debug/dri/$n/name" ]; then
        cut -d' ' -f1 "/sys/kernel/debug/dri/$n/name"
        return 0
    fi
    if [ -r "/sys/class/drm/renderD$n/device/uevent" ]; then
        sed -n 's/^DRIVER=//p' "/sys/class/drm/renderD$n/device/uevent" | head -1
        return 0
    fi
    return 1
}

setup_render_node() {
    chmod 666 /dev/dri/* 2>/dev/null || true
    node=$(getprop ro.boot.redroid_gpu_node)
    if [ -n "$node" ]; then
        setprop gralloc.gbm.device "$node"
        chmod 666 "$node" 2>/dev/null || true
        driver=$(driver_for_render "\${node#/dev/dri/renderD}")
        setup_vulkan "$driver"
        return 0
    fi
    for p in /sys/class/drm/renderD*; do
        [ -e "$p" ] || continue
        d="\${p##*renderD}"
        driver=$(driver_for_render "$d")
        [ -n "$driver" ] || continue
        setup_vulkan "$driver"
        case "$driver" in
            i915|amdgpu|nouveau|virtio_gpu|v3d|vc4|msm_drm|panfrost)
                node="/dev/dri/renderD$d"
                setprop gralloc.gbm.device "$node"
                chmod 666 "$node" 2>/dev/null || true
                return 0
                ;;
        esac
    done
    return 1
}

gpu_setup_host() {
    setprop ro.hardware.egl mesa
    setprop ro.hardware.gralloc gbm
    [ -z "$(getprop ro.boot.redroid_fps)" ] && setprop ro.boot.redroid_fps 60
}

gpu_setup_guest() {
    EGL_DIR=/vendor/lib64/egl
    egl=
    if [ -f $EGL_DIR/libEGL_angle.so ]; then egl=angle
    elif [ -f $EGL_DIR/libEGL_swiftshader.so ]; then egl=swiftshader
    fi
    setprop ro.hardware.egl "$egl"
    setprop ro.hardware.gralloc redroid
    setprop ro.hardware.vulkan pastel
}

mode=$(getprop ro.boot.redroid_gpu_mode guest)
if [ "$mode" = "host" ]; then
    setup_render_node
    gpu_setup_host
elif [ "$mode" = "guest" ]; then
    gpu_setup_guest
elif [ "$mode" = "auto" ]; then
    if setup_render_node; then gpu_setup_host; else gpu_setup_guest; fi
fi
`;

async function patchGpuConfig(container, log) {
  if (!container) return [];
  const chk = await dockerExec(container, 'head -n 3 /vendor/bin/gpu_config.sh 2>/dev/null');
  if (chk.code !== 0 || chk.out.includes('emu-gpu-drm-fallback')) return [];
  const res = await dockerExec(container, 'cat > /vendor/bin/gpu_config.sh && chmod 755 /vendor/bin/gpu_config.sh', GPU_CONFIG_SH);
  if (res.code === 0) {
    if (log) log('realism: patched /vendor/bin/gpu_config.sh (DRM uevent + chmod 666)');
    return ['gpu_config'];
  }
  return [];
}

function cpuTopologyFor(build) {
  const soc = (CATALOGUE.socs || {})[(build || {}).soc] || {};
  const cores = soc.cores || [{ count: 8 }];
  const total = Math.max(4, cores.reduce((a, c) => a + (c.count || 1), 0));
  return { range: `0-${total - 1}\n`, big: '2400000\n', little: '2000000\n' };
}

async function applyProc(container, build, profile, log) {
  const applied = [];
  if (!container) return applied;
  if (typeof profile === 'function') { log = profile; profile = null; }
  const topo = cpuTopologyFor(build);
  const want = versionFor(build);
  const token = want.split('Linux version ')[1].split(' ')[0];
  const cur = await dockerExec(container, 'head -c 200 /proc/version');
  if (!cur.out.includes(token)) {
    const put = await dockerExec(container, `mkdir -p ${REMOTE_DIR}; cat > ${REMOTE_DIR}/version`, want);
    if (put.code === 0 && (await dockerExec(container, `mount --bind ${REMOTE_DIR}/version /proc/version`)).code === 0) {
      applied.push('proc:version');
    }
  }
  const curCmd = await dockerExec(container, 'head -c 240 /proc/cmdline');
  const cmdLow = curCmd.out.toLowerCase();
  const cmdWanted = cmdlineFor(build, profile);
  if (['vmlinuz', 'boot_image', 'crashkernel', 'root=uuid', 'ubuntu'].some(t => cmdLow.includes(t))) {
    const put = await dockerExec(container, `mkdir -p ${REMOTE_DIR}; cat > ${REMOTE_DIR}/cmdline`, cmdWanted);
    if (put.code === 0 && (await dockerExec(container, `mount --bind ${REMOTE_DIR}/cmdline /proc/cmdline`)).code === 0) {
      applied.push('proc:cmdline');
    }
  }
  const coreCount = await dockerExec(container, "grep -c 'CPU implementer' /proc/cpuinfo");
  if (coreCount.out.trim() === '0' || coreCount.out.trim() === '') {
    const put = await dockerExec(container, `mkdir -p ${REMOTE_DIR}; cat > ${REMOTE_DIR}/cpuinfo`, cpuinfoFor(build));
    if (put.code === 0 && (await dockerExec(container, `mount --bind ${REMOTE_DIR}/cpuinfo /proc/cpuinfo`)).code === 0) {
      applied.push('proc:cpuinfo');
    }
  }
  const curRng = await dockerExec(container, 'cat /sys/devices/system/cpu/possible 2>/dev/null');
  if (curRng.out.trim() && curRng.out.trim() !== topo.range.trim()) {
    const put = await dockerExec(container, `mkdir -p ${REMOTE_DIR}; cat > ${REMOTE_DIR}/cpu_range`, topo.range);
    if (put.code === 0 && (await dockerExec(container, `mount --bind ${REMOTE_DIR}/cpu_range /sys/devices/system/cpu/possible; mount --bind ${REMOTE_DIR}/cpu_range /sys/devices/system/cpu/present`)).code === 0) {
      applied.push('sys:cpu_range');
    }
  }
  const curFreq = parseInt((await dockerExec(container, 'cat /sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq 2>/dev/null')).out.trim(), 10);
  if (Number.isFinite(curFreq) && curFreq > 3400000) {
    await dockerExec(container, `mkdir -p ${REMOTE_DIR}; cat > ${REMOTE_DIR}/freq_big`, topo.big);
    await dockerExec(container, `cat > ${REMOTE_DIR}/freq_little`, topo.little);
    await dockerExec(container, `n=0; for p in /sys/devices/system/cpu/cpufreq/policy*/cpuinfo_max_freq; do [ -e "$p" ] || continue; f=${REMOTE_DIR}/freq_big; [ "$n" -ge 4 ] && f=${REMOTE_DIR}/freq_little; mount --bind "$f" "$p" 2>/dev/null || true; n=$((n+1)); done`);
    applied.push('sys:cpufreq');
  }
  const curMem = await dockerExec(container, 'cat /proc/meminfo');
  const mm = curMem.out.match(/^MemTotal:\s+(\d+)\s+kB/m);
  if (mm) {
    const memKb = parseInt(mm[1], 10);
    if (memKb > 14000000 || memKb < 2000000) {
      const put = await dockerExec(container, `mkdir -p ${REMOTE_DIR}; cat > ${REMOTE_DIR}/meminfo`, meminfoFor(curMem.out));
      if (put.code === 0 && (await dockerExec(container, `mount --bind ${REMOTE_DIR}/meminfo /proc/meminfo`)).code === 0) {
        applied.push('proc:meminfo');
      }
    }
  }
  const dmi = await dockerExec(container, '[ -e /sys/devices/virtual/dmi/id/sys_vendor ] && echo present || true');
  if (dmi.out.includes('present')) {
    const mask = await dockerExec(container, `mkdir -p ${REMOTE_DIR}/empty_dmi && chmod 0555 ${REMOTE_DIR}/empty_dmi && mount --bind ${REMOTE_DIR}/empty_dmi /sys/devices/virtual/dmi/id`);
    if (mask.code === 0) applied.push('sys:dmi_masked');
  }
  await dockerExec(container, 'chmod 666 /dev/dri/renderD* 2>/dev/null || true');
  if (applied.length && log) log('realism: ' + applied.join(', '));
  return applied;
}

async function applyHideBinaries(container, log) {
  if (!container) return [];
  const out = [];
  if ((await dockerExec(container, 'chmod 0700 /sbin 2>/dev/null')).code === 0) out.push('sbin=0700');
  const xbin = await dockerExec(container, '[ -e /system/xbin/su ] && echo present || true');
  if (xbin.out.includes('present')) {
    const res = await dockerExec(container, `mkdir -p ${REMOTE_DIR}/empty_xbin && chmod 0700 ${REMOTE_DIR}/empty_xbin && mount --bind ${REMOTE_DIR}/empty_xbin /system/xbin`);
    if (res.code === 0) out.push('xbin=hidden');
  }
  if ((await dockerExec(container, 'pm path com.topjohnwu.magisk >/dev/null 2>&1 && pm uninstall com.topjohnwu.magisk >/dev/null 2>&1')).code === 0) {
    out.push('magisk_apk=removed');
  }
  if (out.length && log) log('realism: ' + out.join(', '));
  return out;
}

// ---------------------------------------------------------------- wlan0
// Same derivation as emu/fingerprint.py:mac_for — the dashboard and the
// pipeline must not hand one device two different Wi-Fi MACs.
function macFor(build, profile) {
  const ouis = (build.macOui && build.macOui.length) ? build.macOui : ['3c:28:6d'];
  const serial = String((profile.ids || {}).serialno || build.device || 'x');
  const h = crypto.createHash('sha256').update(serial).digest();
  const oui = ouis[h.readUInt32BE(0) % ouis.length];
  const tail = crypto.createHash('sha256').update(serial + '|wlan').digest('hex').slice(0, 6);
  return `${oui}:${tail.slice(0, 2)}:${tail.slice(2, 4)}:${tail.slice(4, 6)}`.toLowerCase();
}

function lanIpFor(profile) {
  const serial = String((profile.ids || {}).serialno || 'x');
  const h = crypto.createHash('sha256').update(serial + '|lan').digest('hex');
  const thirds = [0, 1, 4, 8, 16, 20, 50, 100];
  const third = thirds[parseInt(h.slice(0, 2), 16) % thirds.length];
  const fourth = 20 + (parseInt(h.slice(2, 4), 16) % 230);
  return `192.168.${third}.${fourth}`;
}

async function applyWlan(container, build, profile, log) {
  if (!container) return [];
  const applied = [];
  const cur = await dockerExec(container, 'ip -o link show wlan0 2>/dev/null');
  if (!(cur.code === 0 && cur.out.trim())) {
    const mac = macFor(build, profile);
    const cmd = `ip link add wlan0 type dummy && ip link set wlan0 address ${mac} && ip link set wlan0 up`;
    if ((await dockerExec(container, cmd)).code === 0) {
      applied.push('wlan0');
      if (log) log(`realism: wlan0 ${mac}`);
    }
  }
  const addr = await dockerExec(container, 'ip -4 -o addr show wlan0 2>/dev/null');
  if (!/\binet\s+\d/.test(addr.out)) {
    const ip = lanIpFor(profile);
    const add = await dockerExec(container, `ip addr add ${ip}/24 dev wlan0`);
    if (add.code === 0) {
      applied.push(`wlan0-ip=${ip}`);
      if (log) log(`realism: wlan0 ${ip}`);
    } else if (log) {
      log(`realism: wlan0 addr add failed (${add.err.trim().slice(0, 120)})`);
    }
  }
  return applied;
}

// ---------------------------------------------------------------- display
function parseWm(raw) {
  let phys = '', over = '';
  for (const line of String(raw || '').split('\n')) {
    if (line.includes('Physical size:') || line.includes('Physical density:')) {
      phys = line.split(':')[1].trim();
    } else if (line.includes('Override size:') || line.includes('Override density:')) {
      over = line.split(':')[1].trim();
    }
  }
  return { phys, over };
}

async function applyScreen(serial, build, log) {
  const applied = [];
  if (!serial || !build.width || !build.height) return applied;
  const want = `${build.width}x${build.height}`;
  const size = await adbShell(serial, 'wm size');
  const sp = parseWm(size.out);
  if (sp.phys === want && sp.over && sp.over !== want) {
    await adbShell(serial, 'wm size reset', 30000);
    applied.push('size=reset');
  } else if ((sp.over || sp.phys) !== want) {
    await adbShell(serial, `wm size ${want}`, 30000);
    applied.push(`size=${want}`);
  }
  if (build.dpi) {
    const wantDpi = String(build.dpi);
    const dens = await adbShell(serial, 'wm density');
    const dp = parseWm(dens.out);
    if (dp.phys === wantDpi && dp.over) {
      await adbShell(serial, 'wm density reset', 30000);
      applied.push('density=reset');
    } else if ((dp.over || dp.phys) !== wantDpi) {
      await adbShell(serial, `wm density ${wantDpi}`, 30000);
      applied.push(`density=${wantDpi}`);
    }
  }
  const peak = Math.max(60, build.fps || 60);
  await adbShell(serial, `settings put system peak_refresh_rate ${peak}`);
  await adbShell(serial, `settings put system min_refresh_rate ${peak > 60 ? 60 : peak}`);
  if (applied.length && log) log('realism: display ' + applied.join(', '));
  return applied;
}

async function applyHostname(serial, profile, log) {
  const want = (profile.net || {}).hostname;
  if (!serial || !want) return [];
  const cur = await adbShell(serial, 'getprop net.hostname');
  if (cur.out.trim() === want) return [];
  await adbShell(serial, `setprop net.hostname ${want}`);
  if (log) log('realism: hostname ' + want);
  return ['hostname'];
}

// `container` may be omitted: resolved from the published adb port.
async function containerFor(serial) {
  if (!serial || !serial.includes(':')) return null;
  const port = serial.split(':').pop();
  const ps = await sh('docker', ['ps', '-aq'], { timeout: 20000 });
  const ids = ps.out.split(/\s+/).filter(Boolean);
  if (!ids.length) return null;
  const fmt = '{{.Name}} {{with index .HostConfig.PortBindings "5555/tcp"}}{{(index . 0).HostPort}}{{end}}';
  const ins = await sh('docker', ['inspect', '--format', fmt, ...ids], { timeout: 30000 });
  for (const line of ins.out.split('\n')) {
    const [name, hostPort] = line.trim().split(/\s+/);
    if (name && hostPort === port) return name.replace(/^\//, '');
  }
  return null;
}

function batteryFor(profile, serial = '') {
  const seed = String((profile && profile.ids && profile.ids.serialno) || serial || 'x');
  const h = crypto.createHash('sha256').update(seed + '|bat').digest('hex');
  return {
    level: 63 + (parseInt(h.slice(0, 2), 16) % 32),
    temp: 285 + (parseInt(h.slice(2, 4), 16) % 50),
    volt: 3950 + (parseInt(h.slice(4, 6), 16) % 300),
  };
}

async function applyBattery(serial, profile, log) {
  if (!serial) return [];
  const res = await adbShell(serial, 'dumpsys battery');
  if (res.code !== 0 || !res.out) return [];
  const acOn = res.out.includes('AC powered: true');
  const lvl100 = /^\s*level:\s*100\b/m.test(res.out);
  const temp0 = /^\s*temperature:\s*0\b/m.test(res.out);
  if (!acOn && !lvl100 && !temp0) return [];
  const { level, temp, volt } = batteryFor(profile, serial);
  const cmd = `dumpsys battery set ac 0 && dumpsys battery set usb 0 && dumpsys battery set status 3 && dumpsys battery set level ${level} && dumpsys battery set temp ${temp} && dumpsys battery set voltage ${volt}`;
  const set = await adbShell(serial, cmd);
  if (set.code === 0) {
    if (log) log(`realism: battery ${level}% ${(temp / 10).toFixed(1)}C`);
    return [`battery=${level}%`];
  }
  return [];
}

function bootHwFor(build) {
  if (!build) return 'qcom';
  const soc = (CATALOGUE.socs || {})[build.soc] || {};
  const mfr = String(soc.manufacturer || build.soc || '').toLowerCase();
  const plat = build.hardware || soc.platform || '';
  if (mfr.includes('qualcomm')) return 'qcom';
  if (mfr.includes('mediatek')) return plat || 'mtk';
  if (mfr.includes('samsung')) return plat || 'exynos';
  if (mfr.includes('google')) return plat || 'gs201';
  return plat || 'qcom';
}

function oemBootProps(build) {
  if (!build) return {};
  const out = {};
  const soc = (CATALOGUE.socs || {})[build.soc] || {};
  const plat = build.platform || soc.platform || '';
  const board = build.board || build.device || '';
  if (plat) out['ro.boot.hardware.platform'] = plat;
  if (board) out['ro.boot.board_id'] = board;
  const brand = String(build.brand || '').toLowerCase();
  if (brand === 'samsung') out['ro.build.version.oneui'] = '50100';
  else if (brand === 'oppo' || brand === 'oneplus' || brand === 'realme') out['ro.build.version.oplusrom'] = 'V13.1.0';
  const mfr = String(build.socManufacturer || soc.manufacturer || '').toLowerCase();
  if (mfr.includes('mediatek')) {
    if (plat) out['ro.mediatek.platform'] = plat;
    if (build.chipname || plat) out['ro.mediatek.hardware'] = build.chipname || plat;
  }
  return out;
}

async function applyResetprop(container, build, log) {
  if (!container) return [];
  if (typeof build === 'function') { log = build; build = null; }
  const rp = await dockerExec(container, 'command -v resetprop || ls /sbin/resetprop /system/bin/resetprop 2>/dev/null | head -1');
  const bin = rp.out.trim();
  if (rp.code !== 0 || !bin) return [];
  const q = s => "'" + String(s).replace(/'/g, "'\\''") + "'";
  const qbin = q(bin);
  const gp = await dockerExec(container, "getprop | grep -oE '\\[(ro\\.boot\\.redroid[^]]*|ro\\.redroid[^]]*|ro\\.boot\\.qemu|ro\\.kernel\\.qemu)\\]' | tr -d '[]'");
  const keys = gp.out.split('\n').map(s => s.trim()).filter(Boolean);
  const cmds = keys.map(k => `${qbin} --delete ${q(k)}`);

  let setCount = 0;
  const bootHw = bootHwFor(build);
  const curHw = (await dockerExec(container, 'getprop ro.boot.hardware')).out.trim().toLowerCase();
  if (['redroid', 'goldfish', 'qemu', 'vbox'].some(t => curHw.includes(t))) {
    cmds.push(`${qbin} ro.boot.hardware ${q(bootHw)}`);
    setCount++;
  }
  const booted = (await dockerExec(container, 'getprop sys.boot_completed')).out.trim() === '1';
  const curRoHw = (await dockerExec(container, 'getprop ro.hardware')).out.trim().toLowerCase();
  if (booted && ['redroid', 'goldfish', 'qemu', 'vbox'].some(t => curRoHw.includes(t))) {
    cmds.push(`${qbin} ro.hardware ${q(bootHw)}`);
    setCount++;
  }

  const bootOk = {
    'ro.boot.verifiedbootstate': 'green',
    'ro.boot.flash.locked': '1',
    'ro.boot.veritymode': 'enforcing',
    'ro.boot.warranty_bit': '0',
    ...oemBootProps(build),
  };
  if (booted) {
    bootOk['ro.debuggable'] = '0';
    bootOk['ro.adb.secure'] = '1';
    bootOk['ro.build.selinux'] = '1';
  }
  for (const [bk, bv] of Object.entries(bootOk)) {
    const cur = (await dockerExec(container, `getprop ${bk}`)).out.trim();
    if (cur !== bv) {
      cmds.push(`${qbin} ${bk} ${q(bv)}`);
      setCount++;
    }
  }
  if (!cmds.length) return [];
  if ((await dockerExec(container, cmds.join(' && '))).code === 0) {
    const total = keys.length + setCount;
    if (log) log(`realism: scrubbed ${keys.length} redroid props, aligned ${setCount} boot props`);
    return [`resetprop=${total}`];
  }
  return [];
}

async function installBootPersist(container, profile, log) {
  if (!container || !profile || !profile.build) return [];
  const hasAdb = await dockerExec(container, '[ -d /data/adb/post-fs-data.d ] && [ -d /data/adb/service.d ]');
  if (hasAdb.code !== 0) return [];
  const bootHw = bootHwFor(profile.build);
  const mac = macFor(profile.build, profile);
  const ip = lanIpFor(profile);
  const host = (profile.net || {}).hostname || '';
  const bat = batteryFor(profile, '');
  const topo = cpuTopologyFor(profile.build);
  await dockerExec(container, `mkdir -p ${REMOTE_DIR}; cat > ${REMOTE_DIR}/boot_hw`, bootHw + '\n');
  await dockerExec(container, `cat > ${REMOTE_DIR}/wlan.env`, `MAC=${mac}\nIP=${ip}\nHOST=${host}\n`);
  await dockerExec(container, `cat > ${REMOTE_DIR}/battery.env`, `LEVEL=${bat.level}\nTEMP=${bat.temp}\nVOLT=${bat.volt}\n`);
  await dockerExec(container, `cat > ${REMOTE_DIR}/cmdline`, cmdlineFor(profile.build, profile));
  await dockerExec(container, `cat > ${REMOTE_DIR}/cpu_range`, topo.range);
  await dockerExec(container, `cat > ${REMOTE_DIR}/freq_big`, topo.big);
  await dockerExec(container, `cat > ${REMOTE_DIR}/freq_little`, topo.little);

  // post-fs-data runs BEFORE early-boot (gpu_config.sh) and hwcomposer!
  // Preserve ro.boot.redroid_* and ro.hardware here so GPU + native resolution
  // load cleanly, and scrub redroid props in service.d after sys.boot_completed=1.
  const postFs = [
    '#!/system/bin/sh',
    `D=${REMOTE_DIR}`,
    '[ -f "$D/version" ] && mount --bind "$D/version" /proc/version 2>/dev/null',
    '[ -f "$D/cpuinfo" ] && mount --bind "$D/cpuinfo" /proc/cpuinfo 2>/dev/null',
    '[ -f "$D/meminfo" ] && mount --bind "$D/meminfo" /proc/meminfo 2>/dev/null',
    '[ -f "$D/cmdline" ] && mount --bind "$D/cmdline" /proc/cmdline 2>/dev/null',
    '[ -f "$D/cpu_range" ] && mount --bind "$D/cpu_range" /sys/devices/system/cpu/possible 2>/dev/null',
    '[ -f "$D/cpu_range" ] && mount --bind "$D/cpu_range" /sys/devices/system/cpu/present 2>/dev/null',
    'if [ -f "$D/freq_big" ]; then',
    '  n=0; for p in /sys/devices/system/cpu/cpufreq/policy*/cpuinfo_max_freq; do',
    '    [ -e "$p" ] || continue',
    '    f="$D/freq_big"; [ "$n" -ge 4 ] && f="$D/freq_little"',
    '    mount --bind "$f" "$p" 2>/dev/null || true; n=$((n+1))',
    '  done',
    'fi',
    'mkdir -p "$D/empty_dmi" && chmod 0555 "$D/empty_dmi"',
    '[ -e /sys/devices/virtual/dmi/id/sys_vendor ] && mount --bind "$D/empty_dmi" /sys/devices/virtual/dmi/id 2>/dev/null',
    '[ -x "$D/bin/app_process64_wrap" ] && [ -x "$D/libigrealism64.so" ] && mount --bind "$D/bin/app_process64_wrap" /system/bin/app_process64 2>/dev/null || true',
    '[ -x "$D/bin/app_process32_wrap" ] && [ -x "$D/libigrealism32.so" ] && mount --bind "$D/bin/app_process32_wrap" /system/bin/app_process32 2>/dev/null || true',
    'chmod 666 /dev/dri/renderD* 2>/dev/null || true',
    'RP=$(ls /data/adb/magisk/resetprop /sbin/resetprop /system/bin/resetprop 2>/dev/null | head -1)',
    'if [ -n "$RP" ]; then',
    '  [ -f "$D/boot_hw" ] && "$RP" ro.boot.hardware "$(cat "$D/boot_hw")" 2>/dev/null',
    '  "$RP" ro.boot.verifiedbootstate green 2>/dev/null',
    '  "$RP" ro.boot.flash.locked 1 2>/dev/null',
    '  "$RP" ro.boot.veritymode enforcing 2>/dev/null',
    '  "$RP" ro.boot.warranty_bit 0 2>/dev/null',
    'fi',
    '',
  ].join('\n');

  const service = [
    '#!/system/bin/sh',
    `D=${REMOTE_DIR}`,
    'chmod 666 /dev/dri/renderD* 2>/dev/null || true',
    'if [ -f "$D/wlan.env" ]; then',
    '  . "$D/wlan.env"',
    '  if ! ip -o link show wlan0 >/dev/null 2>&1; then',
    '    ip link add wlan0 type dummy 2>/dev/null && ip link set wlan0 address "$MAC" 2>/dev/null && ip link set wlan0 up 2>/dev/null',
    '  fi',
    '  if ! ip -4 -o addr show wlan0 2>/dev/null | grep -q \' inet \'; then',
    '    ip addr add "$IP/24" dev wlan0 2>/dev/null',
    '  fi',
    '  [ -n "$HOST" ] && setprop net.hostname "$HOST" 2>/dev/null',
    'fi',
    '(',
    '  n=0; while [ "$n" -lt 35 ] && [ "$(getprop sys.boot_completed)" != "1" ]; do sleep 1; n=$((n+1)); done',
    '  chmod 666 /dev/dri/renderD* 2>/dev/null || true',
    '  if [ -f "$D/battery.env" ]; then',
    '    . "$D/battery.env"',
    '    dumpsys battery set ac 0 2>/dev/null; dumpsys battery set usb 0 2>/dev/null',
    '    dumpsys battery set status 3 2>/dev/null; dumpsys battery set level "$LEVEL" 2>/dev/null',
    '    dumpsys battery set temp "$TEMP" 2>/dev/null; dumpsys battery set voltage "$VOLT" 2>/dev/null',
    '  fi',
    '  RP=""; [ -x /data/adb/magisk/magisk ] && RP="/data/adb/magisk/magisk resetprop"',
    '  [ -z "$RP" ] && RP=$(command -v resetprop || ls /sbin/resetprop /system/bin/resetprop 2>/dev/null | head -1)',
    '  if [ -n "$RP" ]; then',
    "    for k in $(getprop | grep -oE '\\[(ro\\.boot\\.redroid[^]]*|ro\\.redroid[^]]*|ro\\.boot\\.qemu|ro\\.kernel\\.qemu)\\]' | tr -d '[]'); do",
    '      $RP --delete "$k" 2>/dev/null',
    '    done',
    '    [ -f "$D/boot_hw" ] && $RP ro.hardware "$(cat "$D/boot_hw")" 2>/dev/null',
    '    $RP ro.debuggable 0 2>/dev/null',
    '    $RP ro.adb.secure 1 2>/dev/null',
    '    $RP ro.build.selinux 1 2>/dev/null',
    '  fi',
    '  chmod 0700 /sbin 2>/dev/null',
    '  mkdir -p "$D/empty_xbin" && chmod 0700 "$D/empty_xbin"',
    '  [ -e /system/xbin/su ] && mount --bind "$D/empty_xbin" /system/xbin 2>/dev/null',
    '  for w in 1 2 3; do pm path com.topjohnwu.magisk >/dev/null 2>&1 && pm uninstall com.topjohnwu.magisk >/dev/null 2>&1; sleep 2; done',
    ') &',
    '',
  ].join('\n');

  const p1 = await dockerExec(container, 'cat > /data/adb/post-fs-data.d/99-emu-realism.sh && chmod 755 /data/adb/post-fs-data.d/99-emu-realism.sh', postFs);
  const p2 = await dockerExec(container, 'cat > /data/adb/service.d/99-emu-realism.sh && chmod 755 /data/adb/service.d/99-emu-realism.sh', service);
  if (p1.code === 0 && p2.code === 0) {
    if (log) log('realism: boot-persist installed');
    return ['boot-persist'];
  }
  return [];
}

const PLAY_ATTRIB_PKGS = [
  'com.instagram.android',
  'com.instagram.lite',
  'com.facebook.lite',
  'com.facebook.katana',
];

async function fixPlayInstallers(container, log) {
  if (!container) return [];
  const hasVending = await dockerExec(container, 'pm path com.android.vending >/dev/null 2>&1');
  if (hasVending.code !== 0) return [];
  const fixed = [];
  for (const pkg of PLAY_ATTRIB_PKGS) {
    const info = (await dockerExec(container, `pm list packages -i ${pkg} 2>/dev/null`)).out.trim();
    if (!info.includes(`package:${pkg}`) || info.includes('installer=com.android.vending')) continue;
    const safe = pkg.replace(/\./g, '_');
    const script = [
      'set -e',
      `P=$(pm path ${pkg} 2>/dev/null | head -n1 | cut -d: -f2 | tr -d '\\r')`,
      '[ -n "$P" ] || exit 1',
      'DIR=$(dirname "$P")',
      `STAGE=/data/local/tmp/_reinst_${safe}`,
      'rm -rf "$STAGE"',
      'mkdir -p "$STAGE"',
      'cp "$DIR"/*.apk "$STAGE"/',
      'chmod 0755 "$STAGE" && chmod 0644 "$STAGE"/*.apk',
      'TOT=0',
      'for f in "$STAGE"/*.apk; do',
      '  SZ=$(wc -c < "$f" | tr -d " \\r\\n")',
      '  TOT=$((TOT + SZ))',
      'done',
      'RUN_PM=""',
      'if [ -x /sbin/su ]; then RUN_PM="/sbin/su 2000"',
      'elif [ -x /data/adb/magisk/magisk ]; then RUN_PM="/data/adb/magisk/magisk su 2000"',
      'fi',
      'run_cmd() { if [ -n "$RUN_PM" ]; then $RUN_PM -c "$1"; else sh -c "$1"; fi; }',
      'SID=$(run_cmd "pm install-create -r -g -i com.android.vending -S $TOT" | grep -oE "[0-9]+" | head -n1)',
      '[ -n "$SID" ] || { rm -rf "$STAGE"; exit 1; }',
      'for f in "$STAGE"/*.apk; do',
      '  BN=$(basename "$f")',
      '  SZ=$(wc -c < "$f" | tr -d " \\r\\n")',
      '  run_cmd "pm install-write -S $SZ $SID $BN $f" >/dev/null || { rm -rf "$STAGE"; exit 1; }',
      'done',
      'run_cmd "pm install-commit $SID" >/dev/null',
      'rm -rf "$STAGE"',
      '',
    ].join('\n');
    const r = await dockerExec(container, 'sh -s', script);
    if (r.code === 0) {
      fixed.push(pkg);
      if (log) log(`realism: attributed ${pkg} -> installer=com.android.vending`);
    }
  }
  return fixed;
}

const NATIVE_BIN_DIR = path.join(__dirname, '..', '..', 'emu', 'native', 'bin');
const DEEP_ARTIFACTS = [
  ['app_process64_wrap', `${REMOTE_DIR}/bin/app_process64_wrap`, '0755'],
  ['app_process32_wrap', `${REMOTE_DIR}/bin/app_process32_wrap`, '0755'],
  ['libigrealism64.so', `${REMOTE_DIR}/libigrealism64.so`, '0755'],
  ['libigrealism32.so', `${REMOTE_DIR}/libigrealism32.so`, '0755'],
  ['ig_realism.dex', `${REMOTE_DIR}/ig_realism.dex`, '0644'],
];

function gpuVendorRenderer(build) {
  const gpu = String((build && build.gpu) || '').trim();
  const gl = gpu.toLowerCase();
  const soc = (CATALOGUE.socs || {})[(build && build.soc) || ''] || {};
  const mfr = String(soc.manufacturer || (build && build.soc) || '').toLowerCase();
  if (gl.includes('adreno')) {
    return ['Qualcomm', gpu.includes('(TM)') ? gpu : gpu.replace('Adreno ', 'Adreno (TM) ')];
  }
  if (gl.includes('xclipse')) return ['Samsung', gpu];
  if (gl.includes('mali')) return ['ARM', gpu];
  if (mfr.includes('qualcomm')) return ['Qualcomm', 'Adreno (TM) 642L'];
  return ['ARM', gpu || 'Mali-G68'];
}

function realismEnvFor(profile) {
  const build = (profile && profile.build) || {};
  const [glVendor, glRenderer] = gpuVendorRenderer(build);
  const bootHw = bootHwFor(build);
  const mac = macFor(build, profile);
  const h = crypto.createHash('sha256').update(String((profile && profile.serial) || 'seed')).digest('hex');
  const bssid = `dc:ef:09:${h.slice(0, 2)}:${h.slice(2, 4)}:${h.slice(4, 6)}`;
  const ssid = `HomeNet-${h.slice(6, 10).toUpperCase()}`;
  const ip = lanIpFor(profile);
  const sim = (profile && profile.sim) || {};
  const ids = (profile && profile.ids) || {};
  const soc = (CATALOGUE.socs || {})[build.soc] || {};
  const kernelRel = soc.kernel || '5.10.107-android13-8-00019-g0000000000-ab9967125';
  const mccMnc = String(sim.mccMnc || sim.mcc_mnc || ((sim.mcc && sim.mnc) ? `${sim.mcc}${sim.mnc}` : '') || '310260');
  const carrier = String(sim.operator || 'T-Mobile');
  const iccid = String(sim.iccid || ('8901260' + String(parseInt(h.slice(0, 10), 16)).slice(0, 12)));
  const imsi = String(sim.imsi || (mccMnc + String(parseInt(h.slice(10, 20), 16)).slice(0, 9)));
  const phone = String(sim.phone || ('+1202555' + String(parseInt(h.slice(20, 24), 16) % 10000).padStart(4, '0')));
  const imei = String(ids.imei || ('35824005' + String(parseInt(h.slice(24, 32), 16)).slice(0, 7)));
  const iso = String(sim.iso || 'us').toLowerCase();
  const bat = batteryFor(profile, '');
  return [
    `GL_VENDOR=${glVendor}`,
    `GL_RENDERER=${glRenderer}`,
    `BOOT_HW=${bootHw}`,
    `BOARD=${build.board || bootHw}`,
    `BRAND=${build.brand || 'generic'}`,
    `WIDTH=${build.width || 1080}`,
    `HEIGHT=${build.height || 2400}`,
    `BATTERY_LEVEL=${bat.level}`,
    `BATTERY_VOLT=${bat.volt}`,
    `KERNEL_REL=${kernelRel}`,
    `MAC=${mac}`,
    `BSSID=${bssid}`,
    `SSID=${ssid}`,
    `IP=${ip}`,
    `MCC_MNC=${mccMnc}`,
    `CARRIER=${carrier}`,
    `ICCID=${iccid}`,
    `IMSI=${imsi}`,
    `PHONE=${phone}`,
    `IMEI=${imei}`,
    `ISO=${iso}`,
    '',
  ].join('\n');
}

async function applyDeepHooks(container, profile, log) {
  if (!container || !fs.existsSync(NATIVE_BIN_DIR)) return [];
  for (const [srcName] of DEEP_ARTIFACTS) {
    if (!fs.existsSync(path.join(NATIVE_BIN_DIR, srcName))) return [];
  }
  const prep = [
    `mkdir -p ${REMOTE_DIR}/bin && chmod 0711 ${REMOTE_DIR} ${REMOTE_DIR}/bin`,
    `([ -x ${REMOTE_DIR}/bin/app_process64.orig ] || cp -f /system/bin/app_process64 ${REMOTE_DIR}/bin/app_process64.orig)`,
    `([ -x ${REMOTE_DIR}/bin/app_process32.orig ] || cp -f /system/bin/app_process32 ${REMOTE_DIR}/bin/app_process32.orig)`,
    `chmod 0755 ${REMOTE_DIR}/bin/*.orig`,
    'rm -f /data/adb/post-fs-data.d/98-ig-shim.sh',
    '([ ! -x /sbin/magisk ] || /sbin/magisk --sqlite "REPLACE INTO settings (key,value) VALUES(\'zygisk\',0);" 2>/dev/null || true)',
  ].join(' && ');
  if ((await dockerExec(container, prep)).code !== 0) return [];

  for (const [srcName, remotePath, mode] of DEEP_ARTIFACTS) {
    const buf = fs.readFileSync(path.join(NATIVE_BIN_DIR, srcName));
    const tmpPath = `${remotePath}.tmp`;
    const r = await dockerExecBytes(
      container,
      `cat > ${tmpPath} && chown 0:0 ${tmpPath} && chmod ${mode} ${tmpPath} && mv -f ${tmpPath} ${remotePath}`,
      buf
    );
    if (r.code !== 0) return [];
  }
  await dockerExec(container, `cat > ${REMOTE_DIR}/realism.env && chown 0:0 ${REMOTE_DIR}/realism.env && chmod 0644 ${REMOTE_DIR}/realism.env`, realismEnvFor(profile));
  const [, glRenderer] = gpuVendorRenderer((profile && profile.build) || {});
  if (log) log(`realism: deep hooks installed (${glRenderer})`);
  return ['deep-hooks'];
}

async function apply({ serial, container, profile, log = console.log }) {
  const out = { gpu_config: [], proc: [], wlan: [], display: [], net: [], battery: [], resetprop: [], binaries: [], installer: [], deep_hooks: [], persist: [] };
  try {
    if (!profile || !profile.build) return out;
    const box = container || await containerFor(serial);
    out.gpu_config = await patchGpuConfig(box, log);
    out.proc = await applyProc(box, profile.build, profile, log);
    out.wlan = await applyWlan(box, profile.build, profile, log);
    out.display = await applyScreen(serial, profile.build, log);
    out.net = await applyHostname(serial, profile, log);
    out.battery = await applyBattery(serial, profile, log);
    out.resetprop = await applyResetprop(box, profile.build, log);
    out.binaries = await applyHideBinaries(box, log);
    out.installer = await fixPlayInstallers(box, log);
    out.deep_hooks = await applyDeepHooks(box, profile, log);
    out.persist = await installBootPersist(box, profile, log);
  } catch (e) {
    if (log) log('realism: ' + e.message);
  }
  return out;
}

module.exports = { apply, applyProc, applyWlan, applyScreen, applyHostname,
  applyBattery, applyResetprop, applyHideBinaries, fixPlayInstallers,
  applyDeepHooks, patchGpuConfig, installBootPersist, parseWm, bootHwFor,
  batteryFor, cmdlineFor, gpuVendorRenderer, realismEnvFor,
  containerFor, cpuinfoFor, versionFor, meminfoFor, macFor,
  lanIpFor, REMOTE_DIR, GPU_CONFIG_SH };
