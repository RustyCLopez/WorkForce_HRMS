# Vercel deployment

Live installation: [WorkForce HRMS](https://workforce-hrms-etr.vercel.app).
Production uses TiDB and private Vercel Blob storage in Singapore. The local
XAMPP database is a separate development installation and is not synchronized
automatically with the online database.

Deployment verification passed for all three role logins, private-file protection,
UI/scanner assets, persistent employee photos after redeployment, fresh QR links
on the ETR domain, phone attendance views and cross-session audit refresh. All
238 transferred records and two photos matched the local backup before live
checks. The last full backend run passed 202 Python tests. The camera/QR update
passed 25 focused Python tests and all 62 Node UI tests, covering preview
mirroring, native-detail decoding, larger QR views and expiration cleanup.
Physical webcam/phone scanning and visual acceptance remain for the team.

The Vercel function runs the existing Flask application, including the current
orange-and-white screens, QR attendance, role permissions and reports. XAMPP
remains the local development database. A deployed function cannot connect to
`localhost`, `127.0.0.1` or a private LAN address on your laptop.

## Required services

- An authenticated Vercel account and project.
- A remote MySQL database reachable from Vercel, with the provider's required TLS
  settings. Use a dedicated database account with the required application
  privileges, rather than exposing XAMPP or its root account to the internet.
- A private Vercel Blob store or private S3-compatible bucket for employee photos.
  Keep provider credentials in private environment settings. Images do not need
  public storage access; Flask continues to authorize image requests.

The source configuration is prepared for these services. It does not provision
them, transfer the local database, or publish a deployment by itself. The runtime
rejects a Vercel configuration that still points at local MySQL or filesystem
photo storage.

## Private environment settings

Set the following in the Vercel project's **Settings > Environment Variables**
for each environment that will be deployed, including Preview when testing:

| Variable | Value |
| --- | --- |
| `SECRET_KEY` | A generated secret of at least 32 characters, stable across deployments |
| `DATABASE_URL` | The remote `mysql+pymysql://` connection URL, with URL-encoded credentials and provider-required TLS settings |
| `DATABASE_REQUIRE_TLS` | `true` for remote database administration; TLS is always enabled on Vercel |
| `APP_ENV` | `production` |
| `SESSION_COOKIE_SECURE` | `true` |
| `QR_BASE_URL` | The final HTTPS application origin, without a trailing slash |
| `MEDIA_STORAGE_BACKEND` | `vercel_blob` for private Vercel Blob, or `s3` |
| `BLOB_READ_WRITE_TOKEN` | The private Blob store read-write token; required for `vercel_blob` |
| `BLOB_STORE_ID` | The matching Blob store ID from Vercel, including its optional `store_` prefix |
| `MEDIA_BLOB_PREFIX` | `workforce/photos`, or a distinct folder prefix for the environment |

For the alternative S3 backend, set `MEDIA_S3_BUCKET`, the provider's
`MEDIA_S3_ENDPOINT_URL` and `MEDIA_S3_REGION` when required, and
`MEDIA_S3_PREFIX=workforce/photos`. Supply restricted `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY` credentials through private environment settings.

Use a separate Preview database and media prefix when testing changes. Do not
paste secrets into GitHub, chat, commit messages or `vercel.json`. Local `.env`
files and all `instance/` contents are excluded from deployment. Changing
`SECRET_KEY` invalidates existing sessions and signed QR tokens, so retain it
when updating the same installation.

## Private Vercel Blob photos

Create a **Private** Blob store in the project's Storage tab and connect it to the
environments that need photos. Select `MEDIA_STORAGE_BACKEND=vercel_blob`, keep the
connected `BLOB_READ_WRITE_TOKEN` private, and set the matching `BLOB_STORE_ID`.
The adapter uses the pinned official `vercel-blob==0.6.4` Python package, included
in `requirements-media.txt`. This backend requires Python 3.11 or later.

The adapter uses the synchronous SDK and private streaming downloads. Every read
closes its response and rejects images larger than 4 MB, including responses with
missing size headers. Uploads disable overwrite and random suffixes because the
application already generates unique identifiers. A storage collision cannot
replace a different employee photo. Database rollbacks remove newly created
objects through the existing media cleanup hook.

MySQL references remain `media:<uuid>.jpg`; credentials and provider URLs never
replace those references or appear in employee pages. Existing media endpoints
continue to determine access. Changing storage backends does not automatically
copy files. Use a private backup/restore into an empty database when transferring
an existing installation, as described below.

## Initialize the remote database

Run database administration from a trusted machine with the project source and
dependencies installed. Create an ignored `.env.cloud` file containing the remote
configuration; keep the existing local `.env` intact. Do not set `VERCEL=1` on
this administration machine. Set `DATABASE_REQUIRE_TLS=true` in `.env.cloud` so
migrations, backups and restores verify the database certificate and hostname.
If the provider uses a private CA, also set `DATABASE_SSL_CA_PEM` to its PEM certificate.

For a new, empty remote database, run in the VS Code PowerShell terminal:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m flask --env-file .env.cloud --app app db upgrade
.\.venv\Scripts\python.exe -m flask --env-file .env.cloud --app app setup-local
.\.venv\Scripts\python.exe -m flask --env-file .env.cloud --app app seed-employees
.\.venv\Scripts\python.exe -m flask --env-file .env.cloud --app app check-db --require-account
```

Setup prompts for the initial account password. `setup-local` creates accounts
only when the database is empty; it does not reset passwords on an existing
installation. The seed command safely reuses the five registered sample employee
records without replacing unrelated employees.

If existing attendance, payroll or employee records must move online, use the
application's `backup-db` and `restore-db` commands instead of the empty-database
account/seed setup. A backup includes referenced photos and account hashes, so
keep it private. Migrate the empty target to the same revision as the source
first. Restore requires the exact target database name and refuses any target
that already contains application records. With private Blob or S3 configured in
`.env.cloud`, restore writes included photos to the configured store and preserves their MySQL
references. The `migrate-photos` command converts older inline photos only; it
does not copy existing filesystem media objects to remote storage. Never overwrite a
populated cloud database with sample data.

Migrations and account setup are separate administration steps. The deployed
function never creates tables, seeds users or resets passwords during a request.

The restore tool accepts MariaDB's LONGTEXT representation of application JSON
columns and native MySQL/TiDB JSON without double-encoding values. It still
requires matching column lengths, nullability, primary keys and migration
revision, and refuses a populated target. Inherited text collation annotations
are normalized for this compatibility check.

## Deploy and verify

The existing `api/index.py` exports the Flask WSGI app. `vercel.json` selects
file-based Python Functions and routes all requests through that app, including
`/static/` assets. The `app/` package, templates, icons and vendored QR decoder are
included in the function. Source files are not exposed as a static website.
Python is pinned to 3.13. Install the selected persistent photo backend's
dependency from `requirements-media.txt` as part of the deployment dependencies.
The function region is Singapore (`sin1`), alongside the TiDB and private Blob
storage configured for this installation.

After Vercel authentication and the private configuration are complete:

```powershell
npx vercel login
npx vercel link
npx vercel deploy
```

Verify the Preview deployment before promoting it:

1. All three role logins, logout, permissions and CSRF protection work.
2. CSS, icons, the Digital ID and employee photos load correctly.
3. A photo upload persists after redeployment and remains private.
4. A fresh QR opens the HTTPS application on a phone, and an authorized webcam
   kiosk can scan it. Confirm expiry, duplicate rejection and Time In/Time Out.
5. Attendance changes appear in a second session and in DTR/payroll previews.
6. Employee, leave, payroll and report changes persist in remote MySQL.
7. Requests for `.env`, `instance/`, raw templates, source files and backups do
   not reveal repository or employee data.

Publish the checked version with:

```powershell
npx vercel --prod
```

Set `QR_BASE_URL` to the final Production HTTPS origin and redeploy when that
origin changes. Generate fresh QR codes after switching environments.

## QR attendance updates

QR session resolution includes overnight work, next-day early scan windows and
recorded shifts after a schedule edit. Signed-in owners can refresh an expired
QR from its verification page; anonymous expired links cannot renew themselves.
Both timing settings are positive whole seconds and are editable in Production
environment settings: `SCAN_COOLDOWN_SECONDS=60` and `QR_EXPIRY_SECONDS=300`.
Redeploy after changing either value. No schema migration is needed for this
update. A private pre-update backup was taken; actual TiDB scan, lateness, DTR
and payroll checks passed in a transaction that was rolled back.

## Hosting behavior

- Local Flask uses the existing SSE connection. Vercel uses the authenticated
  short-polling refresh mechanism because its instances do not share the local
  commit broker. Views continue to retrieve committed MySQL state.
- Function-local storage is temporary. Employee photos belong in private Blob or
  S3 storage; downloaded reports/backups must be saved outside the function.
- Camera access works over the deployed HTTPS origin after the user grants
  permission. Video is decoded locally in the browser and is not uploaded.
- The Vercel function is configured for a maximum duration of 30 seconds. Large
  imports, database maintenance and migration jobs run from a trusted machine,
  rather than a web request.

Configuration references: [Vercel Python runtime](https://vercel.com/docs/functions/runtimes/python),
[file-based Python functions](https://vercel.com/docs/functions/runtimes/python/api-directory),
[function configuration and routing](https://vercel.com/docs/project-configuration/vercel-json),
[private Blob storage](https://vercel.com/docs/vercel-blob/private-storage),
[official Python Blob package](https://pypi.org/project/vercel-blob/).
