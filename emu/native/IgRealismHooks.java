package com.igrealism;

import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * In-process Android 13 framework realism hooks (Build, Settings, Connectivity/WIFI,
 * Camera2, Telephony/SIM). Compiled to DEX and loaded in-memory per app UID >= 10000;
 * uses reflection for @hide framework classes so it builds with plain javac + d8.
 */
public final class IgRealismHooks {
    private static final Map<String, String> CFG = new HashMap<String, String>();

    private IgRealismHooks() {}

    public static void init(String cfgText) {
        parseConfig(cfgText);
        exemptHiddenApis();
        try { patchBuild(); } catch (Throwable ignored) {}
        try { patchSettings(); } catch (Throwable ignored) {}
        try { patchServices(); } catch (Throwable ignored) {}
    }

    private static void exemptHiddenApis() {
        try {
            Class<?> vmCls = Class.forName("dalvik.system.VMRuntime");
            Object rt = vmCls.getMethod("getRuntime").invoke(null);
            vmCls.getMethod("setHiddenApiExemptions", String[].class).invoke(rt, (Object) new String[]{"L"});
        } catch (Throwable ignored) {}
    }

    private static void runVerify(Class<?> sp) {
        try {
            Class<?> logCls = Class.forName("android.util.Log");
            Method logI = logCls.getMethod("i", String.class, String.class);
            String dbg = (String) sp.getMethod("get", String.class, String.class).invoke(null, "ro.debuggable", "?");
            String abi = (String) getStaticField(Class.forName("android.os.Build"), "CPU_ABI");
            Object abisObj = getStaticField(Class.forName("android.os.Build"), "SUPPORTED_ABIS");
            String abis = abisObj instanceof String[] ? java.util.Arrays.toString((String[]) abisObj) : "?";
            boolean sbinExists = new java.io.File("/sbin").exists();
            boolean houdiniExists = new java.io.File("/system/lib64/libhoudini.so").exists();
            boolean selinuxExists = new java.io.File("/sys/fs/selinux/enforce").exists();
            String selinuxVal = "?";
            try (java.io.BufferedReader br = new java.io.BufferedReader(new java.io.FileReader("/sys/fs/selinux/enforce"))) {
                selinuxVal = br.readLine();
            } catch (Throwable t) { selinuxVal = t.getClass().getSimpleName(); }
            boolean badMount = false;
            try (java.io.BufferedReader br = new java.io.BufferedReader(new java.io.FileReader("/proc/self/mounts"))) {
                String ln;
                while ((ln = br.readLine()) != null) {
                    if (ln.contains("containerd") || ln.contains("magisk") || ln.contains("/sbin")) { badMount = true; break; }
                }
            } catch (Throwable ignored) {}

            // Test Binder proxies directly via ServiceManager + AIDL stubs
            Class<?> smCls = Class.forName("android.os.ServiceManager");
            Class<?> ibCls = Class.forName("android.os.IBinder");
            Method getSvc = smCls.getMethod("getService", String.class);

            String wifiCheck = "?";
            try {
                Object cb = getSvc.invoke(null, "connectivity");
                Object icm = Class.forName("android.net.IConnectivityManager$Stub").getMethod("asInterface", ibCls).invoke(null, cb);
                Object net = icm.getClass().getMethod("getActiveNetwork").invoke(icm);
                Object nc = icm.getClass().getMethod("getNetworkCapabilities", Class.forName("android.net.Network"), String.class, String.class).invoke(icm, net, "com.instagram.android", null);
                boolean hasWifi = Boolean.TRUE.equals(nc.getClass().getMethod("hasTransport", int.class).invoke(nc, 1));
                boolean hasEth = Boolean.TRUE.equals(nc.getClass().getMethod("hasTransport", int.class).invoke(nc, 3));
                Object ni = icm.getClass().getMethod("getActiveNetworkInfo").invoke(icm);
                String niType = ni != null ? String.valueOf(ni.getClass().getMethod("getTypeName").invoke(ni)) : "null";
                wifiCheck = "wifi=" + hasWifi + ",eth=" + hasEth + ",ni=" + niType;
            } catch (Throwable t) { Throwable c = t.getCause() != null ? t.getCause() : t; wifiCheck = "err:" + c; }

            String wifiMgrCheck = "?";
            try {
                Object wb = getSvc.invoke(null, "wifi");
                Object iwm = Class.forName("android.net.wifi.IWifiManager$Stub").getMethod("asInterface", ibCls).invoke(null, wb);
                int wstate = (Integer) iwm.getClass().getMethod("getWifiEnabledState").invoke(iwm);
                Object wi = iwm.getClass().getMethod("getConnectionInfo", String.class, String.class).invoke(iwm, "com.instagram.android", null);
                wifiMgrCheck = "state=" + wstate + ",ssid=" + (wi != null ? wi.getClass().getMethod("getSSID").invoke(wi) : "null");
            } catch (Throwable t) { Throwable c = t.getCause() != null ? t.getCause() : t; wifiMgrCheck = "err:" + c; }

            String camCheck = "?";
            try {
                Object mb = getSvc.invoke(null, "media.camera");
                Object ics = Class.forName("android.hardware.ICameraService$Stub").getMethod("asInterface", ibCls).invoke(null, mb);
                int ncam = (Integer) ics.getClass().getMethod("getNumberOfCameras", int.class).invoke(ics, 0);
                Object meta0 = ics.getClass().getMethod("getCameraCharacteristics", String.class, int.class, boolean.class).invoke(ics, "0", 33, false);
                camCheck = "ncam=" + ncam + ",meta0=" + (meta0 != null);
            } catch (Throwable t) { Throwable c = t.getCause() != null ? t.getCause() : t; camCheck = "err:" + c + "@" + (c.getStackTrace().length > 0 ? c.getStackTrace()[0].toString() : ""); }

            String glCheck = "?";
            try {
                Object gls = Class.forName("android.opengl.GLES20").getMethod("glGetString", int.class).invoke(null, 0x1F01);
                glCheck = String.valueOf(gls);
            } catch (Throwable t) { glCheck = "err:" + t; }

            String sensorCheck = "?";
            try {
                Class<?> ssmCls = Class.forName("android.hardware.SystemSensorManager");
                Class<?> sCls = Class.forName("android.hardware.Sensor");
                Method mCreate = ssmCls.getDeclaredMethod("nativeCreate", String.class); mCreate.setAccessible(true);
                Method mGet = ssmCls.getDeclaredMethod("nativeGetSensorAtIndex", long.class, sCls, int.class); mGet.setAccessible(true);
                long h = (Long) mCreate.invoke(null, "com.instagram.android");
                int cnt = 0;
                for (int i = 0; i < 16; i++) {
                    Object s = sCls.getDeclaredConstructor().newInstance();
                    if (!Boolean.TRUE.equals(mGet.invoke(null, h, s, i))) break;
                    cnt++;
                }
                sensorCheck = "count=" + cnt;
            } catch (Throwable t) { sensorCheck = "err:" + t; }

            String subCheck = "?";
            try {
                Object sb = getSvc.invoke(null, "isub");
                Object isub = Class.forName("com.android.internal.telephony.ISub$Stub").getMethod("asInterface", ibCls).invoke(null, sb);
                int subCnt = (Integer) isub.getClass().getMethod("getActiveSubInfoCount", String.class, String.class).invoke(isub, "com.instagram.android", null);
                Object subList = isub.getClass().getMethod("getActiveSubscriptionInfoList", String.class, String.class).invoke(isub, "com.instagram.android", null);
                subCheck = "cnt=" + subCnt + ",list=" + (subList instanceof List ? ((List<?>) subList).size() : "?");
            } catch (Throwable t) { Throwable c = t.getCause() != null ? t.getCause() : t; subCheck = "err:" + c; }

            String unameStr = "?";
            try {
                Object u = Class.forName("android.system.Os").getMethod("uname").invoke(null);
                unameStr = u.getClass().getField("release").get(u) + "/" + u.getClass().getField("machine").get(u);
            } catch (Throwable t) { unameStr = "err:" + t; }
            String vk = (String) sp.getMethod("get", String.class, String.class).invoke(null, "ro.hardware.vulkan", "?");

            String inpCheck = "?";
            try {
                Object ib = getSvc.invoke(null, "input");
                Object im = Class.forName("android.hardware.input.IInputManager$Stub").getMethod("asInterface", ibCls).invoke(null, ib);
                int[] ids = (int[]) im.getClass().getMethod("getInputDeviceIds").invoke(im);
                Object dev0 = ids.length > 0 ? im.getClass().getMethod("getInputDevice", int.class).invoke(im, ids[0]) : null;
                inpCheck = java.util.Arrays.toString(ids) + "/" + (dev0 != null ? dev0.getClass().getMethod("getName").invoke(dev0) : "null");
            } catch (Throwable t) { inpCheck = "err:" + t; }

            String batCheck = "?";
            try {
                Object bb = getSvc.invoke(null, "batteryproperties");
                Object bpr = Class.forName("android.os.IBatteryPropertiesRegistrar$Stub").getMethod("asInterface", ibCls).invoke(null, bb);
                Class<?> bpCls = Class.forName("android.os.BatteryProperty");
                Object bp = bpCls.getDeclaredConstructor().newInstance();
                bpr.getClass().getMethod("getProperty", int.class, bpCls).invoke(bpr, 1, bp);
                batCheck = "cc=" + bpCls.getMethod("getLong").invoke(bp);
            } catch (Throwable t) { batCheck = "err:" + t; }

            String featCheck = "?";
            try {
                Object pb = getSvc.invoke(null, "package");
                Object pm = Class.forName("android.content.pm.IPackageManager$Stub").getMethod("asInterface", ibCls).invoke(null, pb);
                Method hsf = pm.getClass().getMethod("hasSystemFeature", String.class, int.class);
                featCheck = "eth=" + hsf.invoke(pm, "android.hardware.ethernet", 0)
                    + ",camF=" + hsf.invoke(pm, "android.hardware.camera.front", 0)
                    + ",tel=" + hsf.invoke(pm, "android.hardware.telephony", 0)
                    + ",gyro=" + hsf.invoke(pm, "android.hardware.sensor.gyroscope", 0);
            } catch (Throwable t) { featCheck = "err:" + t; }

            logI.invoke(null, "IG_REALISM_VERIFY",
                "uid=" + Class.forName("android.os.Process").getMethod("myUid").invoke(null)
                + " ro.debuggable=" + dbg + " abi=" + abi + " abis=" + abis
                + " uname=" + unameStr + " vk=" + vk
                + " sbin=" + sbinExists + " houdini=" + houdiniExists
                + " selinux=" + selinuxExists + "/" + selinuxVal + " badMount=" + badMount
                + " conn=[" + wifiCheck + "] wifi=[" + wifiMgrCheck + "]"
                + " cam=[" + camCheck + "] gl=[" + glCheck + "] sensors=[" + sensorCheck + "]"
                + " sub=[" + subCheck + "] inp=[" + inpCheck + "] bat=[" + batCheck + "] feat=[" + featCheck + "]");
        } catch (Throwable ignored) {}
    }

    private static void parseConfig(String cfgText) {
        if (cfgText == null) return;
        for (String line : cfgText.split("\n")) {
            int eq = line.indexOf('=');
            if (eq > 0) {
                CFG.put(line.substring(0, eq).trim(), line.substring(eq + 1).trim());
            }
        }
    }

    private static String cfg(String key, String defVal) {
        String v = CFG.get(key);
        return (v != null && !v.isEmpty()) ? v : defVal;
    }

    private static int cfgInt(String key, int defVal) {
        try {
            String v = CFG.get(key);
            return (v != null && !v.isEmpty()) ? Integer.parseInt(v.trim()) : defVal;
        } catch (Throwable ignored) {
            return defVal;
        }
    }

    private static void setStaticField(Class<?> cls, String name, Object val) {
        try {
            Field f = cls.getDeclaredField(name);
            f.setAccessible(true);
            f.set(null, val);
        } catch (Throwable ignored) {}
    }

    private static void setField(Object obj, String name, Object val) {
        Class<?> c = obj.getClass();
        while (c != null) {
            try {
                Field f = c.getDeclaredField(name);
                f.setAccessible(true);
                f.set(obj, val);
                return;
            } catch (NoSuchFieldException e) {
                c = c.getSuperclass();
            } catch (Throwable ignored) {
                return;
            }
        }
    }

    private static Object getStaticField(Class<?> cls, String name) {
        try {
            Field f = cls.getDeclaredField(name);
            f.setAccessible(true);
            return f.get(null);
        } catch (Throwable t) {
            return null;
        }
    }

    private static Object getField(Object obj, String name) {
        Class<?> c = obj.getClass();
        while (c != null) {
            try {
                Field f = c.getDeclaredField(name);
                f.setAccessible(true);
                return f.get(obj);
            } catch (NoSuchFieldException e) {
                c = c.getSuperclass();
            } catch (Throwable t) {
                try {
                    Class.forName("android.util.Log").getMethod("w", String.class, String.class, Throwable.class)
                        .invoke(null, "IG_REALISM", "camMeta err", t);
                } catch (Throwable ignored) {}
                return null;
            }
        }
        return null;
    }

    private static void patchBuild() throws Throwable {
        Class<?> buildCls = Class.forName("android.os.Build");
        String hw = cfg("BOOT_HW", "qcom");
        String board = cfg("BOARD", hw);
        setStaticField(buildCls, "HARDWARE", hw);
        setStaticField(buildCls, "BOARD", board);
        setStaticField(buildCls, "TAGS", "release-keys");
        setStaticField(buildCls, "TYPE", "user");
        setStaticField(buildCls, "IS_DEBUGGABLE", Boolean.FALSE);
        setStaticField(buildCls, "IS_USERDEBUG", Boolean.FALSE);
        setStaticField(buildCls, "IS_ENG", Boolean.FALSE);
        setStaticField(buildCls, "IS_USER", Boolean.TRUE);
        setStaticField(buildCls, "IS_EMULATOR", Boolean.FALSE);
        setStaticField(buildCls, "CPU_ABI", "arm64-v8a");
        setStaticField(buildCls, "CPU_ABI2", "armeabi-v7a");
        setStaticField(buildCls, "SUPPORTED_ABIS", new String[]{"arm64-v8a", "armeabi-v7a", "armeabi"});
        setStaticField(buildCls, "SUPPORTED_64_BIT_ABIS", new String[]{"arm64-v8a"});
        setStaticField(buildCls, "SUPPORTED_32_BIT_ABIS", new String[]{"armeabi-v7a", "armeabi"});
    }

    private static void patchSettings() throws Throwable {
        wrapSettingsCache(Class.forName("android.provider.Settings$Global"));
        wrapSettingsCache(Class.forName("android.provider.Settings$Secure"));
    }

    private static Object wrapIContentProvider(final Object realCp) throws Throwable {
        if (realCp == null || Proxy.isProxyClass(realCp.getClass())) return realCp;
        final Class<?> icpCls = Class.forName("android.content.IContentProvider");
        return Proxy.newProxyInstance(
            icpCls.getClassLoader(),
            new Class<?>[]{icpCls},
            new InvocationHandler() {
                @Override
                public Object invoke(Object p, Method m, Object[] args) throws Throwable {
                    if ("call".equals(m.getName()) && args != null && args.length >= 4) {
                        String method = "";
                        String argKey = "";
                        for (int i = 0; i < args.length; i++) {
                            if (args[i] instanceof String) {
                                String s = (String) args[i];
                                if (s.startsWith("GET_")) method = s;
                                else if ("adb_enabled".equals(s) || "development_settings_enabled".equals(s)
                                        || "adb_wifi_enabled".equals(s) || "install_non_market_apps".equals(s)) {
                                    argKey = s;
                                }
                            }
                        }
                        if (!method.isEmpty() && !argKey.isEmpty()) {
                            Object b = Class.forName("android.os.Bundle").getDeclaredConstructor().newInstance();
                            b.getClass().getMethod("putString", String.class, String.class).invoke(b, "value", "0");
                            return b;
                        }
                    }
                    try {
                        return m.invoke(realCp, args);
                    } catch (java.lang.reflect.InvocationTargetException ite) {
                        throw ite.getCause();
                    }
                }
            });
    }

    private static void wrapSettingsCache(Class<?> settingsCls) {
        try {
            Object cache = getStaticField(settingsCls, "sNameValueCache");
            if (cache == null) return;
            final Object holder = getField(cache, "mProviderHolder");
            if (holder != null) {
                Field mpField = holder.getClass().getDeclaredField("mContentProvider");
                mpField.setAccessible(true);
                Object realCp = mpField.get(holder);
                if (realCp != null && !Proxy.isProxyClass(realCp.getClass())) {
                    mpField.set(holder, wrapIContentProvider(realCp));
                }
            }
            Object map = getField(cache, "mValues");
            if (map instanceof Map) {
                @SuppressWarnings("unchecked")
                Map<String, String> m = (Map<String, String>) map;
                m.put("adb_enabled", "0");
                m.put("development_settings_enabled", "0");
                m.put("install_non_market_apps", "0");
            }
        } catch (Throwable ignored) {}
    }

    private static final class PreparedService {
        final String serviceName;
        final Class<?> ibinderCls;
        final Class<?> aidlCls;
        final Method asIf;
        final String descriptor;
        final ServiceDelegate delegate;

        PreparedService(String serviceName, Class<?> ibinderCls, Class<?> aidlCls,
                        Method asIf, String descriptor, ServiceDelegate delegate) {
            this.serviceName = serviceName;
            this.ibinderCls = ibinderCls;
            this.aidlCls = aidlCls;
            this.asIf = asIf;
            this.descriptor = descriptor;
            this.delegate = delegate;
        }
    }

    private static PreparedService prepareService(String serviceName, String aidlName, ServiceDelegate delegate) {
        try {
            Class<?> ibinderCls = Class.forName("android.os.IBinder");
            Class<?> aidlCls = Class.forName(aidlName);
            Class<?> stubCls = Class.forName(aidlName + "$Stub");
            Method asIf = stubCls.getMethod("asInterface", ibinderCls);
            asIf.setAccessible(true);
            String descriptor = (String) stubCls.getField("DESCRIPTOR").get(null);
            return new PreparedService(serviceName, ibinderCls, aidlCls, asIf, descriptor, delegate);
        } catch (Throwable t) {
            return null;
        }
    }

    @SuppressWarnings("unchecked")
    private static void patchServices() throws Throwable {
        final Class<?> smCls = Class.forName("android.os.ServiceManager");
        final Method getSvc = smCls.getDeclaredMethod("getService", String.class);
        getSvc.setAccessible(true);
        final Field cacheField = smCls.getDeclaredField("sCache");
        cacheField.setAccessible(true);
        Object cacheObj = cacheField.get(null);
        if (!(cacheObj instanceof Map)) return;
        final Map<String, Object> realCache = (Map<String, Object>) cacheObj;

        final List<PreparedService> prepared = new ArrayList<PreparedService>();
        PreparedService ps;
        if ((ps = prepareService("connectivity", "android.net.IConnectivityManager", new ConnectivityHandler())) != null) prepared.add(ps);
        if ((ps = prepareService("wifi", "android.net.wifi.IWifiManager", new WifiHandler())) != null) prepared.add(ps);
        if ((ps = prepareService("media.camera", "android.hardware.ICameraService", new CameraHandler())) != null) prepared.add(ps);
        if ((ps = prepareService("isub", "com.android.internal.telephony.ISub", new SubHandler())) != null) prepared.add(ps);
        if ((ps = prepareService("phone", "com.android.internal.telephony.ITelephony", new TelephonyHandler())) != null) prepared.add(ps);
        if ((ps = prepareService("batteryproperties", "android.os.IBatteryPropertiesRegistrar", new BatteryPropsHandler())) != null) prepared.add(ps);
        if ((ps = prepareService("input", "android.hardware.input.IInputManager", new InputHandler())) != null) prepared.add(ps);
        if ((ps = prepareService("package", "android.content.pm.IPackageManager", new PackageHandler())) != null) prepared.add(ps);

        final Runnable amHook = prepareBatteryIntentPatcher();

        if (realCache.size() > 0) {
            wrapAllServices(realCache, getSvc, prepared);
            if (amHook != null) amHook.run();
            maybeRunVerify();
            return;
        }

        // Wait for ActivityThread.bindApplication() -> ServiceManager.initServiceCache()
        // before mutating sCache; Android 13 throws IllegalStateException if sCache is non-empty beforehand.
        Object cacheProxy = Proxy.newProxyInstance(
            Map.class.getClassLoader(),
            new Class<?>[]{Map.class},
            new InvocationHandler() {
                private boolean wrapped = false;
                @Override
                public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
                    try {
                        Object ret = method.invoke(realCache, args);
                        if (!wrapped && "putAll".equals(method.getName())) {
                            wrapped = true;
                            try { cacheField.set(null, realCache); } catch (Throwable ignored) {}
                            wrapAllServices(realCache, getSvc, prepared);
                            if (amHook != null) amHook.run();
                            maybeRunVerify();
                        }
                        return ret;
                    } catch (java.lang.reflect.InvocationTargetException ite) {
                        throw ite.getCause();
                    }
                }
            });
        cacheField.set(null, cacheProxy);
    }

    private static void wrapAllServices(Map<String, Object> sCache, Method getSvc, List<PreparedService> prepared) {
        for (PreparedService ps : prepared) {
            wrapBinderService(sCache, getSvc, ps);
        }
    }

    private static void maybeRunVerify() {
        try {
            Class<?> sp = Class.forName("android.os.SystemProperties");
            String v = (String) sp.getMethod("get", String.class, String.class)
                .invoke(null, "debug.ig_realism.verify", "0");
            if ("1".equals(v)) runVerify(sp);
        } catch (Throwable ignored) {}
    }

    private interface ServiceDelegate {
        Object handle(Object realService, Method method, Object[] args) throws Throwable;
    }

    private static void wrapBinderService(
            Map<String, Object> sCache,
            Method getSvc,
            final PreparedService ps) {
        try {
            final Object realBinder = getSvc.invoke(null, ps.serviceName);
            if (realBinder == null) return;
            final Object realService = ps.asIf.invoke(null, realBinder);
            final String descriptor = ps.descriptor;
            final ServiceDelegate delegate = ps.delegate;

            final Object serviceProxy = Proxy.newProxyInstance(
                ps.aidlCls.getClassLoader(),
                new Class<?>[]{ps.aidlCls},
                new InvocationHandler() {
                    @Override
                    public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
                        if ("asBinder".equals(method.getName())) return realBinder;
                        try {
                            return delegate.handle(realService, method, args);
                        } catch (java.lang.reflect.InvocationTargetException ite) {
                            throw ite.getCause();
                        }
                    }
                });

            Object binderProxy = Proxy.newProxyInstance(
                ps.ibinderCls.getClassLoader(),
                new Class<?>[]{ps.ibinderCls},
                new InvocationHandler() {
                    @Override
                    public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
                        if ("queryLocalInterface".equals(method.getName())
                                && args != null && args.length == 1
                                && descriptor.equals(args[0])) {
                            return serviceProxy;
                        }
                        try {
                            return method.invoke(realBinder, args);
                        } catch (java.lang.reflect.InvocationTargetException ite) {
                            throw ite.getCause();
                        }
                    }
                });

            sCache.put(ps.serviceName, binderProxy);
            if ("package".equals(ps.serviceName)) {
                try {
                    Class<?> atCls = Class.forName("android.app.ActivityThread");
                    setStaticField(atCls, "sPackageManager", serviceProxy);
                } catch (Throwable ignored) {}
            }
        } catch (Throwable ignored) {}
    }

    private static Object makeWifiInfo() {
        try {
            Class<?> wiCls = Class.forName("android.net.wifi.WifiInfo");
            Object wi = wiCls.getDeclaredConstructor().newInstance();
            String mac = cfg("MAC", "14:49:e0:4a:21:8c");
            String bssid = cfg("BSSID", "dc:ef:09:42:a1:18");
            String ssid = cfg("SSID", "HomeNet-5G");
            String ipStr = cfg("IP", "192.168.60.12");

            wiCls.getMethod("setBSSID", String.class).invoke(wi, bssid);
            wiCls.getMethod("setMacAddress", String.class).invoke(wi, mac);
            wiCls.getMethod("setRssi", int.class).invoke(wi, -46);
            wiCls.getMethod("setLinkSpeed", int.class).invoke(wi, 433);
            wiCls.getMethod("setRxLinkSpeedMbps", int.class).invoke(wi, 433);
            wiCls.getMethod("setTxLinkSpeedMbps", int.class).invoke(wi, 433);
            wiCls.getMethod("setFrequency", int.class).invoke(wi, 5180);
            try { wiCls.getMethod("setWifiStandard", int.class).invoke(wi, 5); } catch (Throwable ignored) {}
            try { wiCls.getMethod("setNetworkId", int.class).invoke(wi, 1); } catch (Throwable ignored) {}
            try {
                Class<?> ssidCls = Class.forName("android.net.wifi.WifiSsid");
                Object wSsid = ssidCls.getMethod("fromBytes", byte[].class).invoke(null, ssid.getBytes(StandardCharsets.UTF_8));
                wiCls.getMethod("setSSID", ssidCls).invoke(wi, wSsid);
            } catch (Throwable ignored) {}
            try {
                Class<?> ssCls = Class.forName("android.net.wifi.SupplicantState");
                Object comp = Enum.valueOf((Class) ssCls, "COMPLETED");
                wiCls.getMethod("setSupplicantState", ssCls).invoke(wi, comp);
            } catch (Throwable ignored) {}
            try {
                java.net.InetAddress ia = java.net.InetAddress.getByName(ipStr);
                wiCls.getMethod("setInetAddress", java.net.InetAddress.class).invoke(wi, ia);
            } catch (Throwable ignored) {}
            return wi;
        } catch (Throwable t) {
            return null;
        }
    }

    private static Object patchNetCaps(Object nc) {
        if (nc == null) return null;
        try {
            Class<?> ncCls = nc.getClass();
            Method hasT = ncCls.getMethod("hasTransport", int.class);
            if (Boolean.TRUE.equals(hasT.invoke(nc, 3))) { // TRANSPORT_ETHERNET = 3
                Method copyCtor = null;
                try {
                    Constructor<?> c = ncCls.getDeclaredConstructor(ncCls);
                    c.setAccessible(true);
                    nc = c.newInstance(nc);
                } catch (Throwable ignored) {}
                try { ncCls.getMethod("removeTransportType", int.class).invoke(nc, 3); } catch (Throwable ignored) {}
                try { ncCls.getMethod("addTransportType", int.class).invoke(nc, 1); } catch (Throwable ignored) {} // TRANSPORT_WIFI = 1
                try { ncCls.getMethod("setSSID", String.class).invoke(nc, "\"" + cfg("SSID", "HomeNet-5G") + "\""); } catch (Throwable ignored) {}
                Object wi = makeWifiInfo();
                if (wi != null) {
                    try {
                        Class<?> tiCls = Class.forName("android.net.TransportInfo");
                        ncCls.getMethod("setTransportInfo", tiCls).invoke(nc, wi);
                    } catch (Throwable ignored) {}
                }
            }
        } catch (Throwable ignored) {}
        return nc;
    }

    private static Object makeWifiNetworkInfo() {
        try {
            Class<?> niCls = Class.forName("android.net.NetworkInfo");
            Constructor<?> c = niCls.getDeclaredConstructor(int.class, int.class, String.class, String.class);
            c.setAccessible(true);
            Object ni = c.newInstance(1, 0, "WIFI", "");
            Class<?> dsCls = Class.forName("android.net.NetworkInfo$DetailedState");
            Object connected = Enum.valueOf((Class) dsCls, "CONNECTED");
            niCls.getMethod("setDetailedState", dsCls, String.class, String.class).invoke(ni, connected, "CONNECTED", null);
            try { niCls.getMethod("setIsAvailable", boolean.class).invoke(ni, true); } catch (Throwable ignored) {}
            return ni;
        } catch (Throwable t) {
            return null;
        }
    }

    private static final class ConnectivityHandler implements ServiceDelegate {
        @Override
        public Object handle(Object real, Method m, Object[] args) throws Throwable {
            String name = m.getName();
            if ("getActiveNetworkInfo".equals(name) || "getActiveNetworkInfoForUid".equals(name)) {
                return makeWifiNetworkInfo();
            }
            if ("getNetworkInfo".equals(name) && args != null && args.length >= 1 && Integer.valueOf(1).equals(args[0])) {
                return makeWifiNetworkInfo();
            }
            if ("getAllNetworkInfo".equals(name)) {
                Object ni = makeWifiNetworkInfo();
                if (ni != null) {
                    Object arr = java.lang.reflect.Array.newInstance(ni.getClass(), 1);
                    java.lang.reflect.Array.set(arr, 0, ni);
                    return arr;
                }
            }
            Object res = m.invoke(real, args);
            if ("getNetworkCapabilities".equals(name) || "getRedactedNetworkCapabilitiesForPackage".equals(name)) {
                return patchNetCaps(res);
            }
            if ("getDefaultNetworkCapabilitiesForUser".equals(name) && res instanceof Object[]) {
                Object[] arr = (Object[]) res;
                for (int i = 0; i < arr.length; i++) arr[i] = patchNetCaps(arr[i]);
            }
            return res;
        }
    }

    private static final class WifiHandler implements ServiceDelegate {
        @Override
        public Object handle(Object real, Method m, Object[] args) throws Throwable {
            String name = m.getName();
            if ("getWifiEnabledState".equals(name)) return 3; // WIFI_STATE_ENABLED
            if ("isWifiEnabled".equals(name)) return Boolean.TRUE;
            if ("getConnectionInfo".equals(name)) return makeWifiInfo();
            if ("getFactoryMacAddresses".equals(name)) return new String[]{cfg("MAC", "14:49:e0:4a:21:8c")};
            return m.invoke(real, args);
        }
    }

    private static final class CameraHandler implements ServiceDelegate {
        @Override
        public Object handle(Object real, Method m, Object[] args) throws Throwable {
            String name = m.getName();
            if ("getNumberOfCameras".equals(name)) return 2;
            if ("addListener".equals(name)) {
                Class<?> csCls = Class.forName("android.hardware.CameraStatus");
                Object arr = java.lang.reflect.Array.newInstance(csCls, 2);
                for (int i = 0; i < 2; i++) {
                    Object cs = csCls.getDeclaredConstructor().newInstance();
                    setField(cs, "cameraId", String.valueOf(i));
                    setField(cs, "status", 1); // STATUS_PRESENT
                    setField(cs, "unavailablePhysicalCameras", new String[0]);
                    java.lang.reflect.Array.set(arr, i, cs);
                }
                return arr;
            }
            if ("getCameraCharacteristics".equals(name) && args != null && args.length >= 1) {
                Object meta = buildCameraMetadata(String.valueOf(args[0]));
                if (meta != null) return meta;
            }
            return m.invoke(real, args);
        }

        private Object buildCameraMetadata(String camId) {
            try {
                boolean isFront = "1".equals(camId);
                Class<?> cmCls = Class.forName("android.hardware.camera2.impl.CameraMetadataNative");
                Class<?> ccCls = Class.forName("android.hardware.camera2.CameraCharacteristics");
                Class<?> keyCls = Class.forName("android.hardware.camera2.CameraCharacteristics$Key");
                Method setM = cmCls.getMethod("set", keyCls, Object.class);
                Object meta = cmCls.getDeclaredConstructor().newInstance();

                int w = isFront ? 3264 : 4000;
                int h = isFront ? 2448 : 3000;
                Class<?> rectCls = Class.forName("android.graphics.Rect");
                Object rect = rectCls.getConstructor(int.class, int.class, int.class, int.class).newInstance(0, 0, w, h);
                Class<?> sizeCls = Class.forName("android.util.Size");
                Object psize = sizeCls.getConstructor(int.class, int.class).newInstance(w, h);

                setM.invoke(meta, ccCls.getField("LENS_FACING").get(null), isFront ? 0 : 1);
                setM.invoke(meta, ccCls.getField("INFO_SUPPORTED_HARDWARE_LEVEL").get(null), 1); // FULL
                setM.invoke(meta, ccCls.getField("SENSOR_ORIENTATION").get(null), isFront ? 270 : 90);
                setM.invoke(meta, ccCls.getField("FLASH_INFO_AVAILABLE").get(null), !isFront);
                setM.invoke(meta, ccCls.getField("SENSOR_INFO_ACTIVE_ARRAY_SIZE").get(null), rect);
                setM.invoke(meta, ccCls.getField("SENSOR_INFO_PIXEL_ARRAY_SIZE").get(null), psize);
                setM.invoke(meta, ccCls.getField("LENS_INFO_AVAILABLE_FOCAL_LENGTHS").get(null), new float[]{isFront ? 2.6f : 4.71f});
                setM.invoke(meta, ccCls.getField("REQUEST_AVAILABLE_CAPABILITIES").get(null), new int[]{0}); // BACKWARD_COMPATIBLE

                Class<?> scCls = Class.forName("android.hardware.camera2.params.StreamConfiguration");
                Constructor<?> scCtor = scCls.getConstructor(int.class, int.class, int.class, boolean.class);
                int[][] cfgs = {
                    {0x23, 1920, 1080}, {0x23, 1280, 720}, {0x23, 640, 480},
                    {0x21, w, h}, {0x21, 1920, 1080}, {0x22, 1920, 1080}
                };
                Object scArr = java.lang.reflect.Array.newInstance(scCls, cfgs.length);
                for (int i = 0; i < cfgs.length; i++) {
                    java.lang.reflect.Array.set(scArr, i, scCtor.newInstance(cfgs[i][0], cfgs[i][1], cfgs[i][2], false));
                }
                setM.invoke(meta, ccCls.getField("SCALER_AVAILABLE_STREAM_CONFIGURATIONS").get(null), scArr);
                return meta;
            } catch (Throwable t) {
                try {
                    Class.forName("android.util.Log").getMethod("w", String.class, String.class, Throwable.class)
                        .invoke(null, "IG_REALISM", "camMeta err", t);
                } catch (Throwable ignored) {}
                return null;
            }
        }
    }

    private static final class SubHandler implements ServiceDelegate {
        @Override
        public Object handle(Object real, Method m, Object[] args) throws Throwable {
            String name = m.getName();
            if ("getActiveDataSubscriptionId".equals(name)) return 1;
            if ("getActiveSubIdList".equals(name)) return new int[]{1};
            if ("getActiveSubInfoCount".equals(name) || "getActiveSubInfoCountMax".equals(name)) return 1;
            if ("isActiveSubId".equals(name) || "isSubscriptionEnabled".equals(name)) return Boolean.TRUE;
            if ("getEnabledSubscriptionId".equals(name)) return 1;
            if ("getActiveSubscriptionInfoList".equals(name)) {
                Object si = makeSubInfo();
                if (si != null) return Collections.singletonList(si);
            }
            if ("getActiveSubscriptionInfo".equals(name) || "getActiveSubscriptionInfoForSimSlotIndex".equals(name) || "getActiveSubscriptionInfoForIccId".equals(name)) {
                Object si = makeSubInfo();
                if (si != null) return si;
            }
            return m.invoke(real, args);
        }

        private Object makeSubInfo() {
            try {
                Class<?> siCls = Class.forName("android.telephony.SubscriptionInfo");
                String mccMnc = cfg("MCC_MNC", "310260");
                int mcc = Integer.parseInt(mccMnc.substring(0, 3));
                int mnc = Integer.parseInt(mccMnc.substring(3));
                String carrier = cfg("CARRIER", "T-Mobile");
                String iccid = cfg("ICCID", "8901260123456789012");
                String iso = cfg("ISO", "us");
                for (Constructor<?> c : siCls.getDeclaredConstructors()) {
                    Class<?>[] pts = c.getParameterTypes();
                    if (pts.length == 16 && pts[0] == int.class && pts[1] == String.class) {
                        c.setAccessible(true);
                        return c.newInstance(1, iccid, 0, carrier, carrier, 0, 0xFF009688, "", 0, null,
                                String.valueOf(mcc), String.valueOf(mnc), iso, false, null, iccid);
                    }
                }
                // Fallback to copy/shortest matching constructor with int fields if OEM altered 16-arg ctor
                for (Constructor<?> c : siCls.getDeclaredConstructors()) {
                    Class<?>[] pts = c.getParameterTypes();
                    if (pts.length >= 16 && pts[0] == int.class && pts[1] == String.class) {
                        c.setAccessible(true);
                        Object[] p = new Object[pts.length];
                        p[0] = 1; p[1] = iccid; p[2] = 0; p[3] = carrier; p[4] = carrier;
                        p[5] = 0; p[6] = 0xFF009688; p[7] = ""; p[8] = 0; p[9] = null;
                        p[10] = String.valueOf(mcc); p[11] = String.valueOf(mnc); p[12] = iso; p[13] = false;
                        for (int k = 14; k < pts.length; k++) {
                            if (pts[k] == int.class) p[k] = 0;
                            else if (pts[k] == boolean.class) p[k] = false;
                            else if (pts[k] == String.class) p[k] = "";
                            else p[k] = null;
                        }
                        return c.newInstance(p);
                    }
                }
            } catch (Throwable ignored) {}
            return null;
        }
    }

    private static final class TelephonyHandler implements ServiceDelegate {
        @Override
        public Object handle(Object real, Method m, Object[] args) throws Throwable {
            String name = m.getName();
            if (name.startsWith("getNetworkType") || name.startsWith("getDataNetworkType") || name.startsWith("getVoiceNetworkType")) {
                return 13; // NETWORK_TYPE_LTE
            }
            if (name.startsWith("isDataEnabled") || "isUserDataEnabled".equals(name) || "hasIccCard".equals(name)
                    || "isModemEnabledForSlot".equals(name)) {
                return Boolean.TRUE;
            }
            if ("getActivePhoneType".equals(name) || "getActivePhoneTypeForSlot".equals(name)) {
                return 1; // PHONE_TYPE_GSM
            }
            if ("getSimStateForSlotIndex".equals(name)) return 5; // SIM_STATE_READY
            if ("getImeiForSlot".equals(name) || "getDeviceId".equals(name) || "getDeviceIdWithFeature".equals(name)) {
                return cfg("IMEI", "358240059277798");
            }
            if ("getSubscriberIdForSubscriber".equals(name) || "getSubscriberId".equals(name)) {
                return cfg("IMSI", "310260527220561");
            }
            if ("getIccSerialNumberForSubscriber".equals(name) || "getSimSerialNumber".equals(name)) {
                return cfg("ICCID", "8901260123456789012");
            }
            if ("getLine1NumberForDisplay".equals(name) || "getLine1Number".equals(name)) {
                return cfg("PHONE", "+12025550148");
            }
            return m.invoke(real, args);
        }
    }

    private static Runnable prepareBatteryIntentPatcher() {
        try {
            final Class<?> amCls = Class.forName("android.app.ActivityManager");
            final Field singletonF = amCls.getDeclaredField("IActivityManagerSingleton");
            singletonF.setAccessible(true);
            final Object singleton = singletonF.get(null);
            final Class<?> sCls = Class.forName("android.util.Singleton");
            final Method sGet = sCls.getMethod("get");
            sGet.setAccessible(true);
            final Field instF = sCls.getDeclaredField("mInstance");
            instF.setAccessible(true);
            final Class<?> iamCls = Class.forName("android.app.IActivityManager");
            final Class<?> intentCls = Class.forName("android.content.Intent");
            final Method getAct = intentCls.getMethod("getAction");
            final Method putExtraInt = intentCls.getMethod("putExtra", String.class, int.class);

            return new Runnable() {
                @Override
                public void run() {
                    try {
                        final Object realAm = sGet.invoke(singleton);
                        if (realAm == null || Proxy.isProxyClass(realAm.getClass())) return;
                        Object amProxy = Proxy.newProxyInstance(
                            iamCls.getClassLoader(),
                            new Class<?>[]{iamCls},
                            new InvocationHandler() {
                                @Override
                                public Object invoke(Object proxy, Method m, Object[] args) throws Throwable {
                                    Object ret;
                                    try {
                                        ret = m.invoke(realAm, args);
                                    } catch (java.lang.reflect.InvocationTargetException ite) {
                                        throw ite.getCause();
                                    }
                                    if (intentCls.isInstance(ret)) {
                                        try {
                                            Object act = getAct.invoke(ret);
                                            if ("android.intent.action.BATTERY_CHANGED".equals(act)) {
                                                putExtraInt.invoke(ret, "voltage", cfgInt("BATTERY_VOLT", 4120));
                                                putExtraInt.invoke(ret, "max_charging_voltage", 5000000);
                                                putExtraInt.invoke(ret, "max_charging_current", 2000000);
                                                putExtraInt.invoke(ret, "charge_counter", 3600000);
                                            }
                                        } catch (Throwable ignored) {}
                                    }
                                    return ret;
                                }
                            });
                        instF.set(singleton, amProxy);
                    } catch (Throwable ignored) {}
                }
            };
        } catch (Throwable t) {
            return null;
        }
    }

    private static final class BatteryPropsHandler implements ServiceDelegate {
        private final Method setLongM;

        BatteryPropsHandler() {
            Method m = null;
            try {
                Class<?> bpCls = Class.forName("android.os.BatteryProperty");
                m = bpCls.getMethod("setLong", long.class);
                m.setAccessible(true);
            } catch (Throwable ignored) {}
            this.setLongM = m;
        }

        @Override
        public Object handle(Object real, Method m, Object[] args) throws Throwable {
            if ("getProperty".equals(m.getName()) && args != null && args.length >= 2 && args[0] instanceof Integer && args[1] != null && setLongM != null) {
                int id = (Integer) args[0];
                long val = Long.MIN_VALUE;
                if (id == 1) val = 3600000L; // CHARGE_COUNTER (uAh)
                else if (id == 2) val = -245000L; // CURRENT_NOW (uA)
                else if (id == 3) val = -230000L; // CURRENT_AVERAGE (uA)
                else if (id == 4) val = (long) cfgInt("BATTERY_LEVEL", 75); // CAPACITY (%)
                else if (id == 5) val = 14000000000L; // ENERGY_COUNTER (nWh)
                else if (id == 6) val = 3L; // DISCHARGING
                if (val != Long.MIN_VALUE) {
                    setLongM.invoke(args[1], val);
                    return 0;
                }
            }
            return m.invoke(real, args);
        }
    }

    private static final class InputHandler implements ServiceDelegate {
        private final Constructor<?> idCtor;
        private final Method addRangeM;
        private final Object touchDev;
        private final Object keysDev;

        InputHandler() {
            Constructor<?> c = null;
            Method am = null;
            Object td = null;
            Object kd = null;
            try {
                Class<?> idCls = Class.forName("android.view.InputDevice");
                Class<?> kcmCls = Class.forName("android.view.KeyCharacterMap");
                c = idCls.getDeclaredConstructor(
                    int.class, int.class, int.class, String.class, int.class, int.class,
                    String.class, boolean.class, int.class, int.class, kcmCls,
                    boolean.class, boolean.class, boolean.class, boolean.class, boolean.class);
                c.setAccessible(true);
                am = idCls.getDeclaredMethod("addMotionRange",
                    int.class, int.class, float.class, float.class, float.class, float.class, float.class);
                am.setAccessible(true);

                float w = (float) Math.max(720, cfgInt("WIDTH", 1080)) - 1f;
                float h = (float) Math.max(1280, cfgInt("HEIGHT", 2400)) - 1f;
                td = c.newInstance(
                    101, 1, 0, "focaltech_ts", 0x2808, 0x0101,
                    "4b9c8d2a1e0f7a3b5c6d8e9f0a1b2c3d4e5f6a7b",
                    false, 0x1002, 0, null, false, false, false, false, false);
                am.invoke(td, 0, 0x1002, 0f, w, 0f, 0f, 1f);    // AXIS_X
                am.invoke(td, 1, 0x1002, 0f, h, 0f, 0f, 1f);    // AXIS_Y
                am.invoke(td, 2, 0x1002, 0f, 1f, 0f, 0f, 0.01f); // AXIS_PRESSURE
                am.invoke(td, 4, 0x1002, 0f, 100f, 0f, 0f, 1f);  // AXIS_TOUCH_MAJOR

                kd = c.newInstance(
                    102, 1, 0, "gpio-keys", 0x0001, 0x0001,
                    "7a3b5c6d8e9f0a1b2c3d4e5f6a7b4b9c8d2a1e0f",
                    false, 0x101, 1, null, false, false, false, false, false);
            } catch (Throwable ignored) {}
            this.idCtor = c;
            this.addRangeM = am;
            this.touchDev = td;
            this.keysDev = kd;
        }

        private static int[] mergeInputDeviceIds(int[] realIds) {
            // Keep VIRTUAL_KEYBOARD (-1) and any real input devices so InputManager.getInputDevice(-1)
            // never returns null and KeyCharacterMap.load(-1) never crashes on paste/key events.
            List<Integer> out = new ArrayList<Integer>();
            out.add(101);
            out.add(102);
            boolean hasVirtual = false;
            if (realIds != null) {
                for (int rid : realIds) {
                    if (rid == -1) hasVirtual = true;
                    if (rid != 101 && rid != 102 && !out.contains(rid)) out.add(rid);
                }
            }
            if (!hasVirtual) out.add(-1);
            int[] arr = new int[out.size()];
            for (int i = 0; i < out.size(); i++) arr[i] = out.get(i);
            return arr;
        }

        @Override
        public Object handle(Object real, Method m, Object[] args) throws Throwable {
            String name = m.getName();
            if (touchDev != null && keysDev != null) {
                if ("getInputDeviceIds".equals(name)) {
                    int[] realIds = null;
                    try { realIds = (int[]) m.invoke(real, args); } catch (Throwable ignored) {}
                    return mergeInputDeviceIds(realIds);
                }
                if ("getInputDevice".equals(name) && args != null && args.length >= 1 && args[0] instanceof Integer) {
                    int id = (Integer) args[0];
                    if (id == 101) return touchDev;
                    if (id == 102) return keysDev;
                }
            }
            return m.invoke(real, args);
        }
    }

    private static final class PackageHandler implements ServiceDelegate {
        private static final String[] ADD_FEATURES = {
            "android.hardware.camera.front",
            "android.hardware.camera.autofocus",
            "android.hardware.camera.flash",
            "android.hardware.camera.any",
            "android.hardware.telephony",
            "android.hardware.telephony.gsm",
            "android.hardware.telephony.ims",
            "android.hardware.sensor.gyroscope",
            "android.hardware.sensor.light",
            "android.hardware.sensor.proximity",
            "android.hardware.location.gps",
            "android.hardware.touchscreen.multitouch",
        };
        private final boolean isGoogleBrand = "google".equalsIgnoreCase(cfg("BRAND", ""));
        private final Method getListM;
        private final Constructor<?> plsCtor;
        private final Constructor<?> fiCtor;
        private final Field fiNameF;

        PackageHandler() {
            Method gl = null;
            Constructor<?> pc = null;
            Constructor<?> fc = null;
            Field nf = null;
            try {
                Class<?> plsCls = Class.forName("android.content.pm.ParceledListSlice");
                gl = plsCls.getMethod("getList");
                gl.setAccessible(true);
                pc = plsCls.getConstructor(List.class);
                pc.setAccessible(true);
                Class<?> fiCls = Class.forName("android.content.pm.FeatureInfo");
                fc = fiCls.getDeclaredConstructor();
                fc.setAccessible(true);
                nf = fiCls.getField("name");
                nf.setAccessible(true);
            } catch (Throwable ignored) {}
            this.getListM = gl;
            this.plsCtor = pc;
            this.fiCtor = fc;
            this.fiNameF = nf;
        }

        private boolean shouldHide(String fname) {
            if (fname == null) return false;
            if ("android.hardware.ethernet".equals(fname)) return true;
            if (!isGoogleBrand && fname.startsWith("com.google.android.feature.PIXEL")) return true;
            return false;
        }

        private boolean shouldAdd(String fname) {
            if (fname == null) return false;
            for (String f : ADD_FEATURES) {
                if (f.equals(fname)) return true;
            }
            return false;
        }

        @Override
        public Object handle(Object real, Method m, Object[] args) throws Throwable {
            String name = m.getName();
            if ("hasSystemFeature".equals(name) && args != null && args.length >= 1 && args[0] instanceof String) {
                String fn = (String) args[0];
                if (shouldHide(fn)) return Boolean.FALSE;
                if (shouldAdd(fn)) return Boolean.TRUE;
            }
            Object ret = m.invoke(real, args);
            if ("getSystemAvailableFeatures".equals(name) && ret != null && getListM != null && plsCtor != null && fiCtor != null && fiNameF != null) {
                try {
                    Object raw = getListM.invoke(ret);
                    if (raw instanceof List) {
                        List<Object> out = new ArrayList<Object>();
                        java.util.HashSet<String> seen = new java.util.HashSet<String>();
                        for (Object item : (List<?>) raw) {
                            Object nObj = item != null ? fiNameF.get(item) : null;
                            String fn = nObj != null ? String.valueOf(nObj) : null;
                            if (shouldHide(fn)) continue;
                            out.add(item);
                            if (fn != null) seen.add(fn);
                        }
                        for (String add : ADD_FEATURES) {
                            if (!seen.contains(add)) {
                                Object fi = fiCtor.newInstance();
                                fiNameF.set(fi, add);
                                out.add(fi);
                            }
                        }
                        return plsCtor.newInstance(out);
                    }
                } catch (Throwable ignored) {}
            }
            return ret;
        }
    }
}
