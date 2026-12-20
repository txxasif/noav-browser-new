/** Remote dev-control endpoints: override Target ID & force-stop running batches. */
import { jsonResponse } from '../http.js';

export async function handleRemoteGet(db) {
  try {
    const row = await db
      .prepare('SELECT override_target_id, force_stop, updated_at, status_json, status_at FROM remote_config WHERE id = 1')
      .first();
    let status = {};
    try {
      status = row && row.status_json ? JSON.parse(row.status_json) : {};
    } catch (_) {
      status = {};
    }
    return jsonResponse({
      success: true,
      override_target_id: (row && row.override_target_id) || '',
      force_stop: Boolean(row && row.force_stop),
      updated_at: (row && row.updated_at) || null,
      status,
      status_at: (row && row.status_at) || null,
    });
  } catch (err) {
    return jsonResponse({ success: false, message: err.message }, 500);
  }
}

export async function handleRemoteHeartbeat(db, body) {
  try {
    const clean = {
      running: Boolean(body && body.running),
      mode: String((body && body.mode) || 'turbo').slice(0, 16),
      batch_id: String((body && body.batch_id) || '').slice(0, 24),
      completed_jobs: Number((body && body.completed_jobs) || 0) || 0,
      success_jobs: Number((body && body.success_jobs) || 0) || 0,
      failed_jobs: Number((body && body.failed_jobs) || 0) || 0,
      total_jobs: Number((body && body.total_jobs) || 0) || 0,
      target_id: String((body && body.target_id) || '').slice(0, 24),
    };
    const now = new Date().toISOString();
    const sjson = JSON.stringify(clean);
    await db
      .prepare(
        `
        INSERT INTO remote_config (id, override_target_id, force_stop, status_json, status_at)
        VALUES (1, '', 0, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          status_json = excluded.status_json,
          status_at = excluded.status_at
      `
      )
      .bind(sjson, now)
      .run();

    const row = await db
      .prepare('SELECT override_target_id, force_stop, updated_at FROM remote_config WHERE id = 1')
      .first();
    return jsonResponse({
      success: true,
      override_target_id: (row && row.override_target_id) || '',
      force_stop: Boolean(row && row.force_stop),
      updated_at: (row && row.updated_at) || null,
    });
  } catch (err) {
    return jsonResponse({ success: false, message: err.message }, 500);
  }
}

export async function handleAdminRemoteSet(db, body) {
  try {
    const rawId = String(body.override_target_id ?? '').trim();
    if (rawId && !/^\d+$/.test(rawId)) {
      return jsonResponse({ success: false, message: 'Target ID must be numeric (or empty to disable).' }, 400);
    }
    const forceStop = body.force_stop ? 1 : 0;
    const now = new Date().toISOString();
    await db
      .prepare(
        `
        INSERT INTO remote_config (id, override_target_id, force_stop, updated_at)
        VALUES (1, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          override_target_id = excluded.override_target_id,
          force_stop = excluded.force_stop,
          updated_at = excluded.updated_at
      `
      )
      .bind(rawId, forceStop, now)
      .run();

    return jsonResponse({
      success: true,
      override_target_id: rawId,
      force_stop: Boolean(forceStop),
      updated_at: now,
    });
  } catch (err) {
    return jsonResponse({ success: false, message: err.message }, 500);
  }
}
