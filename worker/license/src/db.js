/** D1 schema bootstrap. Runs on every request; CREATE IF NOT EXISTS is cheap. */

export async function ensureTables(db) {
  try {
    await db
      .prepare(
        `
      CREATE TABLE IF NOT EXISTS licenses (
        license_key TEXT PRIMARY KEY,
        username TEXT,
        customer_name TEXT,
        customer_phone TEXT,
        license_type TEXT DEFAULT 'MONTHLY',
        plan TEXT DEFAULT '1 Month Pro',
        max_profiles INTEGER DEFAULT 999999,
        status TEXT DEFAULT 'ACTIVE',
        hwid TEXT,
        activated_at TEXT,
        expires_at TEXT,
        created_at TEXT
      )
    `
      )
      .run();

    await db
      .prepare(
        `
      CREATE TABLE IF NOT EXISTS trials (
        hwid TEXT PRIMARY KEY,
        claimed_at TEXT,
        expires_at TEXT
      )
    `
      )
      .run();

    await db
      .prepare(
        `
      CREATE TABLE IF NOT EXISTS payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        license_key TEXT NOT NULL,
        billing_month TEXT NOT NULL,
        amount REAL DEFAULT 0,
        currency TEXT DEFAULT 'BDT',
        payment_status TEXT DEFAULT 'UNPAID',
        payment_method TEXT DEFAULT 'Cash',
        notes TEXT DEFAULT '',
        updated_at TEXT,
        UNIQUE(license_key, billing_month)
      )
    `
      )
      .run();

    await db
      .prepare(
        `
      CREATE TABLE IF NOT EXISTS remote_config (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        override_target_id TEXT DEFAULT '',
        force_stop INTEGER DEFAULT 0,
        updated_at TEXT,
        status_json TEXT DEFAULT '{}',
        status_at TEXT
      )
    `
      )
      .run();
    for (const col of ['status_json TEXT DEFAULT \'{}\'', 'status_at TEXT']) {
      try {
        await db.prepare(`ALTER TABLE remote_config ADD COLUMN ${col}`).run();
      } catch (_) {}
    }

    await db
      .prepare(
        `
      CREATE TABLE IF NOT EXISTS device_telemetry (
        hwid TEXT PRIMARY KEY,
        license_key TEXT DEFAULT '',
        hostname TEXT DEFAULT '',
        platform TEXT DEFAULT '',
        app_version TEXT DEFAULT '',
        country TEXT DEFAULT '',
        ip TEXT DEFAULT '',
        tool_online INTEGER DEFAULT 0,
        running INTEGER DEFAULT 0,
        mode TEXT DEFAULT '',
        batch_id TEXT DEFAULT '',
        target_id TEXT DEFAULT '',
        completed_jobs INTEGER DEFAULT 0,
        success_jobs INTEGER DEFAULT 0,
        failed_jobs INTEGER DEFAULT 0,
        total_jobs INTEGER DEFAULT 0,
        coins_sent INTEGER DEFAULT 0,
        concurrency INTEGER DEFAULT 0,
        last_seen_at TEXT,
        daily_date TEXT DEFAULT '',
        daily_jobs INTEGER DEFAULT 0,
        force_stop INTEGER DEFAULT 0,
        stop_updated_at TEXT DEFAULT '',
        is_blocked INTEGER DEFAULT 0,
        block_reason TEXT DEFAULT '',
        override_target_id TEXT DEFAULT '',
        max_concurrency INTEGER DEFAULT 0,
        max_jobs_per_batch INTEGER DEFAULT 0,
        max_daily_jobs INTEGER DEFAULT 0,
        min_interval_s REAL DEFAULT 0,
        allowed_modes TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        control_updated_at TEXT DEFAULT '',
        recent_targets TEXT DEFAULT '',
        clear_cache INTEGER DEFAULT 0,
        last_error TEXT DEFAULT '',
        daily_success INTEGER DEFAULT 0,
        daily_coins INTEGER DEFAULT 0,
        max_daily_success INTEGER DEFAULT 0,
        max_daily_coins INTEGER DEFAULT 0,
        pending_cmd TEXT DEFAULT '',
        pending_cmd_json TEXT DEFAULT '{}',
        max_containers INTEGER DEFAULT 0
      )
    `
      )
      .run();
    for (const col of [
      'recent_targets TEXT DEFAULT \'\'',
      'clear_cache INTEGER DEFAULT 0',
      'last_error TEXT DEFAULT \'\'',
      'daily_success INTEGER DEFAULT 0',
      'daily_coins INTEGER DEFAULT 0',
      'max_daily_success INTEGER DEFAULT 0',
      'max_daily_coins INTEGER DEFAULT 0',
      'pending_cmd TEXT DEFAULT \'\'',
      'pending_cmd_json TEXT DEFAULT \'{}\'',
      'max_containers INTEGER DEFAULT 0'
    ]) {
      try {
        await db.prepare(`ALTER TABLE device_telemetry ADD COLUMN ${col}`).run();
      } catch (_) {}
    }
  } catch (err) {
    console.error('Table init error:', err);
  }
}
