// Entry point: `npm start`. Starts listening, then prepares the database.
//
// The database being unreachable (quota, network, a Neon restart) must not stop
// the process: requests get a 503 from the error handler and the API heals as
// soon as migrations can run again. A real migration bug still exits, so a
// deploy cannot silently ship a broken schema.
import { createApp } from './app.js';
import { env } from './config/env.js';
import { startCleanupSchedule } from './db/cleanup.js';
import { describeDatabaseError, isDatabaseUnavailable } from './db/errors.js';
import { runMigrations } from './db/migrate.js';
import { pool } from './db/pool.js';

const MIGRATION_RETRY_INITIAL_MS = 5_000;
const MIGRATION_RETRY_MAX_MS = 60_000;

const server = createApp().listen(env.port, (err?: Error) => {
  if (err) {
    console.error('Could not start the server:', err);
    process.exit(1);
  }
  console.log(`Talentry API listening on http://localhost:${env.port}`);
});

void prepareDatabase();

async function prepareDatabase() {
  let delay = MIGRATION_RETRY_INITIAL_MS;

  for (;;) {
    try {
      await runMigrations();
      console.log('Database prepared.');
      return;
    } catch (err) {
      if (!isDatabaseUnavailable(err)) {
        console.error('Could not prepare the database:', err);
        process.exit(1);
      }
      console.error(
        `Database unavailable (${describeDatabaseError(err)}); ` +
          `retrying in ${delay / 1000}s.`,
      );
      await new Promise((resolve) => setTimeout(resolve, delay));
      delay = Math.min(delay * 2, MIGRATION_RETRY_MAX_MS);
    }
  }
}

// Old job payloads, read notifications and finished agent history are removed
// in the background so the database does not fill up.
startCleanupSchedule();

// Ctrl+C / deploy restarts: stop accepting requests, then close DB connections.
function shutdown() {
  server.close(() => {
    void pool.end().then(() => process.exit(0));
  });
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
