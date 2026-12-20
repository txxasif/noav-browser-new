/** Hidden per-device telemetry, live job visibility, and optional remote limits/controls. */
import { jsonResponse } from '../http.js';

function cleanStr(val, maxLen = 64) {
  return String(val ?? '').trim().slice(0, maxLen);
}

function cleanInt(val, min = 0, max = 1000000) {
  const n = parseInt(val, 10);
  if (!Number.isFinite(n)) return 0;
  return Math.min(Math.max(n, min), max);
}

function cleanFloat(val, min = 0, max = 86400) {
  const n = parseFloat(val);
  if (!Number.isFinite(n)) return 0;
  return Math.min(Math.max(n, min), max);
}

function policyFromRow(row) {
  if (!row) {
    return {
      ok: true,
      force_stop: false,
      stop_updated_at: '',
      is_blocked: false,
      block_reason: '',
      override_target_id: '',
      max_concurrency: 0,
      max_containers: 0,
      max_jobs_per_batch: 0,
      max_daily_jobs: 0,
      daily_jobs: 0,
      max_daily_success: 0,
      daily_success: 0,
      max_daily_coins: 0,
      daily_coins: 0,
      min_interval_s: 0,
      allowed_modes: '',
      control_updated_at: '',
      clear_cache: false,
      pending_cmd: '',
      pending_cmd_json: {},
    };
  }
  let cmdCfg = {};
  try {
    cmdCfg = row.pending_cmd_json ? JSON.parse(row.pending_cmd_json) : {};
  } catch (_) {
    cmdCfg = {};
  }
  return {
    ok: true,
    force_stop: Boolean(row.force_stop),
    stop_updated_at: row.stop_updated_at || '',
    is_blocked: Boolean(row.is_blocked),
    block_reason: row.block_reason || '',
    override_target_id: row.override_target_id || '',
    max_concurrency: Number(row.max_concurrency || 0),
    max_containers: Number(row.max_containers || 0),
    max_jobs_per_batch: Number(row.max_jobs_per_batch || 0),
    max_daily_jobs: Number(row.max_daily_jobs || 0),
    daily_jobs: Number(row.daily_jobs || 0),
    max_daily_success: Number(row.max_daily_success || 0),
    daily_success: Number(row.daily_success || 0),
    max_daily_coins: Number(row.max_daily_coins || 0),
    daily_coins: Number(row.daily_coins || 0),
    min_interval_s: Number(row.min_interval_s || 0),
    allowed_modes: row.allowed_modes || '',
    control_updated_at: row.control_updated_at || '',
    clear_cache: Boolean(row.clear_cache),
    pending_cmd: row.pending_cmd || '',
    pending_cmd_json: cmdCfg,
  };
}

export async function handleLicenseHeartbeat(db, request, body) {
  try {
    const hwid = cleanStr(body && body.hwid, 128);
    if (!hwid) {
      return jsonResponse({ ok: false, message: 'Missing hwid' }, 400);
    }

    const licenseKey = cleanStr(body && body.license_key, 64);
    const hostname = cleanStr(body && body.hostname, 64);
    const platform = cleanStr(body && body.platform, 32);
    const appVersion = cleanStr(body && body.app_version, 24);
    const running = body && body.running ? 1 : 0;
    const mode = cleanStr(body && body.mode, 24);
    const batchId = cleanStr(body && body.batch_id, 32);
    const targetId = cleanStr(body && body.target_id, 32);
    const completedJobs = cleanInt(body && body.completed_jobs, 0, 10000000);
    const successJobs = cleanInt(body && body.success_jobs, 0, 10000000);
    const failedJobs = cleanInt(body && body.failed_jobs, 0, 10000000);
    const totalJobs = cleanInt(body && body.total_jobs, 0, 10000000);
    const coinsSent = cleanInt(body && body.coins_sent, 0, 100000000);
    const concurrency = cleanInt(body && body.concurrency, 0, 1024);
    const jobsDelta = cleanInt(body && body.jobs_delta, 0, 100000);
    const successDelta = cleanInt(body && body.success_delta, 0, 100000);
    const coinsDelta = cleanInt(body && body.coins_delta, 0, 100000000);
    const lastError = cleanStr(body && body.last_error, 240);

    const country = cleanStr((request.cf && request.cf.country) || '', 8);
    const ip = cleanStr(request.headers.get('CF-Connecting-IP') || '', 64);
    const now = new Date().toISOString();
    const today = now.slice(0, 10);

    const existing = await db
      .prepare('SELECT daily_date, daily_jobs, daily_success, daily_coins, recent_targets FROM device_telemetry WHERE hwid = ?')
      .bind(hwid)
      .first();

    let nextDailyJobs = jobsDelta;
    let nextDailySuccess = successDelta;
    let nextDailyCoins = coinsDelta;
    if (existing && existing.daily_date === today) {
      nextDailyJobs = Number(existing.daily_jobs || 0) + jobsDelta;
      nextDailySuccess = Number(existing.daily_success || 0) + successDelta;
      nextDailyCoins = Number(existing.daily_coins || 0) + coinsDelta;
    }

    let recents = [];
    try {
      recents = existing && existing.recent_targets ? JSON.parse(existing.recent_targets) : [];
      if (!Array.isArray(recents)) recents = [];
    } catch (_) {
      recents = [];
    }
    if (targetId && /^\d+$/.test(targetId)) {
      recents = [targetId, ...recents.filter((t) => t !== targetId)].slice(0, 5);
    }
    const recentTargetsJson = JSON.stringify(recents);

    await db
      .prepare(
        `
        INSERT INTO device_telemetry (
          hwid, license_key, hostname, platform, app_version, country, ip,
          tool_online, running, mode, batch_id, target_id,
          completed_jobs, success_jobs, failed_jobs, total_jobs, coins_sent, concurrency,
          last_seen_at, daily_date, daily_jobs, daily_success, daily_coins, recent_targets, last_error
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(hwid) DO UPDATE SET
          license_key = CASE WHEN excluded.license_key != '' THEN excluded.license_key ELSE device_telemetry.license_key END,
          hostname = CASE WHEN excluded.hostname != '' THEN excluded.hostname ELSE device_telemetry.hostname END,
          platform = CASE WHEN excluded.platform != '' THEN excluded.platform ELSE device_telemetry.platform END,
          app_version = CASE WHEN excluded.app_version != '' THEN excluded.app_version ELSE device_telemetry.app_version END,
          country = CASE WHEN excluded.country != '' THEN excluded.country ELSE device_telemetry.country END,
          ip = CASE WHEN excluded.ip != '' THEN excluded.ip ELSE device_telemetry.ip END,
          tool_online = 1,
          running = excluded.running,
          mode = excluded.mode,
          batch_id = excluded.batch_id,
          target_id = excluded.target_id,
          completed_jobs = excluded.completed_jobs,
          success_jobs = excluded.success_jobs,
          failed_jobs = excluded.failed_jobs,
          total_jobs = excluded.total_jobs,
          coins_sent = excluded.coins_sent,
          concurrency = excluded.concurrency,
          last_seen_at = excluded.last_seen_at,
          daily_date = excluded.daily_date,
          daily_jobs = excluded.daily_jobs,
          daily_success = excluded.daily_success,
          daily_coins = excluded.daily_coins,
          recent_targets = excluded.recent_targets,
          last_error = excluded.last_error
      `
      )
      .bind(
        hwid, licenseKey, hostname, platform, appVersion, country, ip,
        running, mode, batchId, targetId,
        completedJobs, successJobs, failedJobs, totalJobs, coinsSent, concurrency,
        now, today, nextDailyJobs, nextDailySuccess, nextDailyCoins, recentTargetsJson, lastError
      )
      .run();

    const row = await db.prepare('SELECT * FROM device_telemetry WHERE hwid = ?').bind(hwid).first();
    const policy = policyFromRow(row);
    if (row && (row.clear_cache || row.pending_cmd)) {
      await db
        .prepare('UPDATE device_telemetry SET clear_cache = 0, pending_cmd = \'\', pending_cmd_json = \'{}\' WHERE hwid = ?')
        .bind(hwid)
        .run();
    }
    return jsonResponse(policy);
  } catch (err) {
    return jsonResponse({ ok: false, message: err.message }, 500);
  }
}

export async function handleAdminDevicesList(db) {
  try {
    const rows = await db
      .prepare(
        `
        SELECT
          dt.*,
          l.username AS lic_username,
          l.customer_name AS lic_customer_name,
          l.customer_phone AS lic_customer_phone,
          l.plan AS lic_plan,
          l.license_type AS lic_type,
          l.status AS lic_status,
          l.expires_at AS lic_expires_at,
          l.license_key AS lic_bound_key
        FROM device_telemetry dt
        LEFT JOIN licenses l
          ON (dt.license_key != '' AND dt.license_key = l.license_key COLLATE NOCASE)
          OR (dt.hwid = l.hwid)
        ORDER BY dt.last_seen_at DESC
      `
      )
      .all();

    const list = rows.results || [];
    const today = new Date().toISOString().slice(0, 10);
    const devices = list.map((r) => {
      const sameDay = r.daily_date === today;
      return {
        ...r,
        effective_key: r.license_key || r.lic_bound_key || '',
        daily_jobs: sameDay ? Number(r.daily_jobs || 0) : 0,
        daily_success: sameDay ? Number(r.daily_success || 0) : 0,
        daily_coins: sameDay ? Number(r.daily_coins || 0) : 0,
      };
    });

    return jsonResponse({ success: true, devices, server_time: new Date().toISOString() });
  } catch (err) {
    return jsonResponse({ success: false, message: err.message }, 500);
  }
}

export async function handleAdminDeviceControl(db, body) {
  try {
    const action = cleanStr(body && body.action, 32) || 'set_limits';
    const now = new Date().toISOString();

    if (action === 'stop_all') {
      await db
        .prepare('UPDATE device_telemetry SET force_stop = 1, stop_updated_at = ?, control_updated_at = ? WHERE running = 1')
        .bind(now, now)
        .run();
      return jsonResponse({ success: true, stop_updated_at: now });
    }

    const hwid = cleanStr(body && body.hwid, 128);
    if (!hwid) {
      return jsonResponse({ success: false, message: 'Missing hwid' }, 400);
    }

    if (action === 'revoke_key') {
      await db.prepare('UPDATE licenses SET status = \'REVOKED\' WHERE hwid = ?').bind(hwid).run();
      await db
        .prepare('UPDATE device_telemetry SET force_stop = 1, stop_updated_at = ?, clear_cache = 1, control_updated_at = ? WHERE hwid = ?')
        .bind(now, now, hwid)
        .run();
      return jsonResponse({ success: true });
    }

    if (action === 'unbind_hwid') {
      await db.prepare('UPDATE licenses SET hwid = NULL WHERE hwid = ?').bind(hwid).run();
      await db
        .prepare('UPDATE device_telemetry SET force_stop = 1, stop_updated_at = ?, clear_cache = 1, control_updated_at = ? WHERE hwid = ?')
        .bind(now, now, hwid)
        .run();
      return jsonResponse({ success: true });
    }

    if (action === 'force_reauth') {
      await db
        .prepare('UPDATE device_telemetry SET clear_cache = 1, control_updated_at = ? WHERE hwid = ?')
        .bind(now, hwid)
        .run();
      return jsonResponse({ success: true });
    }

    if (action === 'delete') {
      await db.prepare('DELETE FROM device_telemetry WHERE hwid = ?').bind(hwid).run();
      return jsonResponse({ success: true });
    }

    if (action === 'reset_daily') {
      const today = now.slice(0, 10);
      await db
        .prepare('UPDATE device_telemetry SET daily_date = ?, daily_jobs = 0, daily_success = 0, daily_coins = 0 WHERE hwid = ?')
        .bind(today, hwid)
        .run();
      return jsonResponse({ success: true });
    }

    if (action === 'start_job') {
      const mode = cleanStr(body && body.mode, 24) || 'pure-api';
      const targetId = cleanStr(body && body.target_id, 32);
      if (targetId && !/^\d+$/.test(targetId)) {
        return jsonResponse({ success: false, message: 'Target ID must be numeric.' }, 400);
      }
      const count = cleanInt(body && body.count, 0, 100000);
      const conc = cleanInt(body && body.concurrency, 0, 512);
      const cmdJson = JSON.stringify({ mode, target_id: targetId, count, concurrency: conc });
      await db
        .prepare(
          'UPDATE device_telemetry SET force_stop = 0, is_blocked = 0, pending_cmd = \'start\', pending_cmd_json = ?, control_updated_at = ? WHERE hwid = ?'
        )
        .bind(cmdJson, now, hwid)
        .run();
      return jsonResponse({ success: true });
    }

    if (action === 'stop') {
      await db
        .prepare(
          'UPDATE device_telemetry SET force_stop = 1, stop_updated_at = ?, control_updated_at = ? WHERE hwid = ?'
        )
        .bind(now, now, hwid)
        .run();
      return jsonResponse({ success: true, stop_updated_at: now });
    }

    if (action === 'allow') {
      await db
        .prepare('UPDATE device_telemetry SET force_stop = 0, is_blocked = 0, control_updated_at = ? WHERE hwid = ?')
        .bind(now, hwid)
        .run();
      return jsonResponse({ success: true });
    }

    if (action === 'block') {
      const reason = cleanStr(body && body.block_reason, 160);
      await db
        .prepare(
          'UPDATE device_telemetry SET is_blocked = 1, force_stop = 1, stop_updated_at = ?, block_reason = ?, control_updated_at = ? WHERE hwid = ?'
        )
        .bind(now, reason, now, hwid)
        .run();
      return jsonResponse({ success: true });
    }

    if (action === 'unblock') {
      await db
        .prepare('UPDATE device_telemetry SET is_blocked = 0, force_stop = 0, control_updated_at = ? WHERE hwid = ?')
        .bind(now, hwid)
        .run();
      return jsonResponse({ success: true });
    }

    if (action === 'reset_all') {
      await db
        .prepare(
          `
          UPDATE device_telemetry SET
            force_stop = 0,
            is_blocked = 0,
            block_reason = '',
            override_target_id = '',
            max_concurrency = 0,
            max_containers = 0,
            max_jobs_per_batch = 0,
            max_daily_jobs = 0,
            max_daily_success = 0,
            max_daily_coins = 0,
            min_interval_s = 0,
            allowed_modes = '',
            pending_cmd = '',
            pending_cmd_json = '{}',
            control_updated_at = ?
          WHERE hwid = ?
        `
        )
        .bind(now, hwid)
        .run();
      return jsonResponse({ success: true });
    }

    // Default: set_limits (optional fields: empty/0 = unlimited)
    const rawTarget = cleanStr(body && body.override_target_id, 32);
    if (rawTarget && !/^\d+$/.test(rawTarget)) {
      return jsonResponse({ success: false, message: 'Override Target ID must be numeric or empty.' }, 400);
    }
    const maxConc = cleanInt(body && body.max_concurrency, 0, 1024);
    const maxContainers = cleanInt(body && body.max_containers, 0, 256);
    const maxBatch = cleanInt(body && body.max_jobs_per_batch, 0, 1000000);
    const maxDaily = cleanInt(body && body.max_daily_jobs, 0, 10000000);
    const maxDailySuccess = cleanInt(body && body.max_daily_success, 0, 10000000);
    const maxDailyCoins = cleanInt(body && body.max_daily_coins, 0, 1000000000);
    const minInterval = cleanFloat(body && body.min_interval_s, 0, 3600);
    const allowedModes = cleanStr(body && body.allowed_modes, 32);
    const isBlocked = body && body.is_blocked ? 1 : 0;
    const blockReason = cleanStr(body && body.block_reason, 160);
    const notes = cleanStr(body && body.notes, 240);

    await db
      .prepare(
        `
        UPDATE device_telemetry SET
          override_target_id = ?,
          max_concurrency = ?,
          max_containers = ?,
          max_jobs_per_batch = ?,
          max_daily_jobs = ?,
          max_daily_success = ?,
          max_daily_coins = ?,
          min_interval_s = ?,
          allowed_modes = ?,
          is_blocked = ?,
          block_reason = ?,
          notes = ?,
          control_updated_at = ?
        WHERE hwid = ?
      `
      )
      .bind(
        rawTarget, maxConc, maxContainers, maxBatch, maxDaily, maxDailySuccess, maxDailyCoins, minInterval,
        allowedModes, isBlocked, blockReason, notes, now, hwid
      )
      .run();

    const row = await db.prepare('SELECT * FROM device_telemetry WHERE hwid = ?').bind(hwid).first();
    return jsonResponse({ success: true, device: row });
  } catch (err) {
    return jsonResponse({ success: false, message: err.message }, 500);
  }
}
