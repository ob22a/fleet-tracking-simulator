# Shared team database and change tracking

The simulator keeps its curated network (stops, routes, congestion segments, buses) in its **own**
database. This is not the Spring passenger database: Spring only receives the network when someone
presses **Publish**.

## How it runs today

- One simulator process runs on one machine.
- `store.url` in `config/simulator.config.yaml` selects the database. The default is a local SQLite file
  (`data/velocity-sim.db`), which is good for one person and for tests.
- All access goes through SQLAlchemy (`backend/src/velocity_sim/store/`), so the same code runs on
  PostgreSQL.

## Moving to one shared online database

When the team wants everyone to see what the others added, point every simulator at one hosted
PostgreSQL database:

```yaml
store:
  url: postgresql+psycopg://velocity:${DB_PASSWORD}@db.example.com:5432/velocity_sim
```

```bash
cd backend && .venv/bin/pip install -e ".[postgres]"   # adds the psycopg driver
```

Any managed PostgreSQL works, for example Neon, Supabase, Railway, Render or a small VM.
Tables are created automatically on first start. Each teammate can open the curation UI against the
shared database. The machine that runs the live simulation picks up changes within about a second,
because it watches the network revision (see below).

Check your database before the team relies on it. The store and API tests can run unchanged against
PostgreSQL (each test creates and drops its own throw-away database, so the user needs `CREATEDB`):

```bash
export VSIM_TEST_POSTGRES_URL=postgresql+psycopg://velocity:secret@localhost:5432/postgres
make test-postgres
```

These tests pass against PostgreSQL 19 (beta) as well as SQLite.

Things to agree on as a team:

| Topic | Suggestion |
|---|---|
| Credentials | One database user per person, or at least per machine. Keep passwords in env vars (`${DB_PASSWORD}`), never in the file. |
| Network access | Allow only the team's IPs, or use the provider's SSL-only connection string. |
| Backups | Turn on the provider's daily backups. Additionally, **Export** the network JSON before big edits. |
| Schema changes | Today tables are created with `create_all` and a `meta.schema_version` row. Before the schema changes for real, add Alembic migrations. |

## Who changed what

What is already implemented (works on SQLite and PostgreSQL):

1. **Author on every request.** The UI sends an `X-Author` header with the name each person types
   in the top bar (remembered in the browser). Without it, `curation.author` from the config is used.
2. **Row stamps.** Every stop, route, segment and bus has `created_by`, `updated_by`, `created_at`,
   `updated_at` and a `version` number.
3. **Append-only audit log.** Every create, update, delete and import writes a row to `audit_log`
   (`at`, `author`, `action`, `entity`, `entity_id`, `entity_code`, a readable `summary`, and the
   `before`/`after` JSON for edits). This happens in the same transaction as the change, so the
   log can't miss a change.
4. **Network revision.** The highest `audit_log.id` is the network revision. The running simulator
   checks it every second and reloads the network when it changes. The UI shows "network changed by
   <name>". Publish packages carry the revision they were built from.
5. **Optimistic locking.** Edits may send the `version` they loaded. If someone else saved in
   between, the API answers `409 Conflict` with who changed it, instead of silently overwriting.
6. **Views.** In the UI, the History tab lists recent changes and contributors.
   `GET /api/v1/network/audit?author=hanna` and `GET /api/v1/network/contributors` give the same
   data over the API.

Possible next steps, if the team needs them:

- **Named network versions.** Store a snapshot (the export package) whenever someone publishes, with
  a label, and allow "restore version N". `publish_log` already records who published which revision.
- **Review before publish.** Publishing only from a named version that a second person approved.
- **Database-level audit.** On PostgreSQL, a trigger-based audit table (or `pgaudit`) to also catch
  edits made outside the simulator, for example in psql.
- **Real identities.** Replace the typed name with sign-in (for example GitHub OAuth in front of the
  simulator) so the author can't be spoofed.

## Buses and Spring

Buses are created in the simulator UI (Buses tab: pick a route, how many, and optional
per-bus behaviour). They reach Spring inside the published network package (`buses[]`), so the
ingest endpoint never sees an unknown bus.

Seeding buses on the Spring side directly would also be easy: the same package format can be loaded
by a Spring `CommandLineRunner` or a Flyway seed. That would only matter if Spring needed buses before
the first publish. Spring would still have to accept the simulator's bus codes.
