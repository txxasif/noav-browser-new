/** Admin auth + license key generator. Behavior unchanged from original. */

export const DEFAULT_ADMIN_PASSWORD = 'tarek123';

export function checkAdminAuth(request, env) {
  const adminPass = (env.ADMIN_PASSWORD || DEFAULT_ADMIN_PASSWORD).trim();
  const authHeader = request.headers.get('Authorization') || '';
  const adminKeyHeader = request.headers.get('X-Admin-Key') || '';
  const token = authHeader.replace('Bearer ', '').trim();
  return token === adminPass || adminKeyHeader === adminPass;
}

export function generateKey() {
  const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  const seg = (start) =>
    Array.from(bytes.subarray(start, start + 4), (b) => chars[b % chars.length]).join('');
  return `NOVA-${seg(0)}-${seg(4)}-${seg(8)}`;
}
