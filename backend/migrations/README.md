# Database revisions

`uv run python scripts/migrate.py` applies `0001_initial` once, with composite tenant foreign keys,
PostgreSQL FORCE RLS and append-only triggers. `0001_initial.sql` is the generated immutable schema receipt.
Only the migration owner connects through `MIGRATION_DATABASE_URL`; API/worker use the non-owner
`kuanguard` role with NOBYPASSRLS. Credentials stay in ignored development `.env` / production secret manager.

Rollback is a verified database-and-object restore from the backup made before migration, into a new
isolated database first, followed by a connection switch. Never drop tables to simulate rollback.
Future schema changes must add a numbered revision and verify upgrade plus restore; editing the model
alone does not alter existing installations.

Incremental revisions preserve existing rows and completed jobs:

- `0002_review_policy`: explicit single-actor/contract independent review policy.
- `0003_portfolio_projection`: bounded tenant-scoped portfolio cache.
- `0004_retest_verification`: verified retest evidence.
- `0005_worker_claim_token`: stale-worker fencing.
- `0006_service_ledger_immutable`: append-only service units.
- `0007_drafts_tickets`: actor-scoped expiring drafts and ticket messages.
- `0008_training_rights`: immutable finite included/gift/manual seats and usage ledger.
- `0009_project_execution`: task sidecars/dependencies, meeting decisions, costs and explicit dispatch resources.
- `0010_tenant_lifecycle`: reviewed offboarding plans and privileged erasure receipts (no runtime grants on receipts).
- `0011_20260910_partner_platform`: additive Partner ownership, individual delegation, identity routing, credits, branding/domains, feature flags and audit; existing customer service tables and data are retained.
- `0012_report_templates`: tenant-owned immutable DOCX versions and issuer/project selection history. PostgreSQL enables forced RLS and append-only triggers and revokes runtime updates/deletes. SQLite uses append-only triggers. No existing publication or report artifact is rewritten.
- `0013_endpoint_upload`: scoped EndpointHealth upload grants and immutable receipt bindings; forced RLS, tenant composite foreign keys, no runtime grant deletion or receipt mutation.
- `0014_endpoint_deployments`: project/batch/asset/class-bound download requests and immutable deployment-to-grant history; forced RLS and tenant composite references. Enrollment and client binding secrets are stored only as hashes. Revocation preserves historical evidence.

The 2026-10-17 isolated EndpointHealth PostgreSQL rehearsal used the real full runner,
upgraded a preserved 0012 dump, replayed 0014, and restored a new dump into a new database.
Existing 103 business tables were unchanged; data, RLS, owners and effective application
privileges matched after restore. This is separate from the older metadata-created UAT
installation below and does not authorize upgrading that database. See
`docs/integrations/endpoint-project-local.md` for the runtime and evidence boundary.

The 2026-10-08 local UI/UX UAT database was originally created from metadata without a revision ledger.
After an online backup and isolated restore rehearsal, only `upgrade_report_templates` was applied;
its new ledger records only the actual 0012 increment, not invented prior migrations. Do not run full
setup against that fixture database to infer historical revisions. PostgreSQL upgrade/RLS qualification
for 0012 remains pending; the local SQLite receipt does not qualify that deployment.

The subsequent security runtime increment adds Redis rate limits and read-only operational aggregates only; it has no database revision and must not rerun prior migrations or seed data.

Revisions 0009 and 0010 are independent additions; a deployment may have received 0010 first while the
execution module was still under test. Applying the remaining numbered revision is idempotent and does
not rewrite either schema or pre-existing business rows. Runtime always receives all applicable revisions
before the new handlers are enabled. Tests exercise the same numbered migration path against PostgreSQL.
