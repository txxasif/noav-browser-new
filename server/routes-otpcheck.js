/** Mail OTP Checker API — POST /api/otpcheck { emails: [...] } -> { results: [...] }.
 * One short-lived `python -m emu.otpcheck` per request (parallel inside); no engine slot.
 */
const EMAIL = /^[^\s@|,;]+@[^\s@|,;]+\.[A-Za-z]{2,}$/;

module.exports = function handleOtpCheck(req, res, urlObj, pathname, ctx) {
  if (pathname !== '/api/otpcheck' || req.method !== 'POST') return false;
  let body = '';
  req.on('data', chunk => { body += chunk; });
  req.on('end', () => {
    let emails = [];
    try { emails = (JSON.parse(body || '{}').emails || []); } catch (e) {}
    let hints = {};
    try { hints = JSON.parse(body || '{}').hints || {}; } catch (e) {}
    emails = Array.from(new Set(emails.map(e => String(e).trim().toLowerCase()).filter(e => EMAIL.test(e)))).slice(0, 30);
    if (!emails.length) return ctx.sendJson(req, res, { ok: false, error: 'no valid emails' }, 400);
    const { execFile } = require('child_process');
    execFile(ctx.PYTHON_BIN, ['-m', 'emu.otpcheck'].concat(emails.map(e => {
      const h = String(hints[e] || '').toLowerCase();
      return /^(mailcf|priyo|grabmail)$/.test(h) ? e + '|' + h : e;
    })),
      { cwd: ctx.ROOT_DIR, timeout: 90000, maxBuffer: 2 * 1024 * 1024,
        env: Object.assign({}, process.env, { PYTHONPATH: ctx.ROOT_DIR, PYTHONUTF8: '1' }) },
      (err, stdout) => {
        try {
          const last = String(stdout || '').trim().split('\n').pop();
          ctx.sendJson(req, res, { ok: true, results: JSON.parse(last) });
        } catch (e) {
          ctx.sendJson(req, res, { ok: false, error: (err && err.message) || 'otp check failed' }, 500);
        }
      });
  });
  return true;
};
