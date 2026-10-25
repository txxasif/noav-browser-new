#!/usr/bin/env python3
"""Local no-auth HTTP(S) relay -> authenticated upstream proxy.

Android's global http_proxy cannot carry credentials, so the emulator points at
this relay (172.17.0.1:18080) and the relay injects Proxy-Authorization upstream.
"""
import asyncio
import base64
import sys

UP_HOST, UP_PORT = "niceproxy.io", 17521
UP_USER, UP_PASS = "tg94uMsGtY_73mj-country-US", "pwNn3xRyj"
LISTEN = ("0.0.0.0", 18080)
AUTH = "Basic " + base64.b64encode(f"{UP_USER}:{UP_PASS}".encode()).decode()

N = 0


def log(msg):
    print(msg, file=sys.stderr, flush=True)


async def pipe(r, w, tag):
    total = 0
    try:
        while True:
            chunk = await r.read(65536)
            if not chunk:
                break
            total += len(chunk)
            w.write(chunk)
            await w.drain()
    except Exception:
        pass
    finally:
        try:
            w.close()
        except Exception:
            pass
    log(f"  {tag} closed, {total} bytes")


async def handle(creader, cwriter):
    global N
    N += 1
    cid = N
    peer = cwriter.get_extra_info("peername")
    try:
        head = await asyncio.wait_for(creader.readuntil(b"\r\n\r\n"), timeout=20)
    except Exception:
        cwriter.close()
        return

    lines = head.split(b"\r\n")
    method, target, ver = (lines[0].split(b" ") + [b"", b""])[:3]
    method = method.decode(errors="replace")
    target = target.decode(errors="replace") if method != "CONNECT" else target.decode(errors="replace")
    log(f"[{cid}] {peer} {method} {target[:90]}")

    try:
        u_r, u_w = await asyncio.wait_for(
            asyncio.open_connection(UP_HOST, UP_PORT), timeout=25)
    except Exception as e:
        log(f"[{cid}] upstream connect failed: {e}")
        cwriter.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
        await cwriter.drain()
        cwriter.close()
        return

    if method == "CONNECT":
        req = (b"CONNECT " + target.encode() + b" HTTP/1.1\r\n"
               b"Host: " + target.encode() + b"\r\n"
               b"Proxy-Authorization: " + AUTH.encode() + b"\r\n\r\n")
        u_w.write(req)
        await u_w.drain()
        resp = await u_r.readuntil(b"\r\n\r\n")
        if b" 200" not in resp.split(b"\r\n")[0]:
            log(f"[{cid}] upstream refused: {resp[:80]!r}")
            cwriter.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            await cwriter.drain()
            cwriter.close()
            u_w.close()
            return
        cwriter.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await cwriter.drain()
        await asyncio.gather(pipe(creader, u_w, f"[{cid}] up"),
                             pipe(u_r, cwriter, f"[{cid}] down"))
        return

    # plain HTTP: forward the whole request to the upstream proxy
    out = (lines[0] + b"\r\n"
           + b"Proxy-Authorization: " + AUTH.encode() + b"\r\n"
           + b"\r\n".join(lines[1:]))
    u_w.write(out)
    await u_w.drain()
    body = b""
    try:
        body = await asyncio.wait_for(creader.read(65536), timeout=3)
    except Exception:
        pass
    if body:
        u_w.write(body)
        await u_w.drain()
    await asyncio.gather(pipe(u_r, cwriter, f"[{cid}] resp"),
                         pipe(creader, u_w, f"[{cid}] req"))


async def main():
    srv = await asyncio.start_server(handle, *LISTEN)
    log(f"relay listening on {LISTEN[0]}:{LISTEN[1]} -> {UP_HOST}:{UP_PORT}")
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
