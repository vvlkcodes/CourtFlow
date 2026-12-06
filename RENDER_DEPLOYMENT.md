# CourtFlow on Render + Supabase

## Supabase preparation

The Supabase project is created in `ap-south-1` (Mumbai). Its migrations create the application's 32 tables in `courtflow_private`, a private document bucket, and the private `document_blobs` table. Do not expose `courtflow_private` in the Supabase Data API. API roles `anon` and `authenticated` are denied schema usage and table/sequence privileges; the application must use a server-side database connection.

In Supabase Dashboard, open **Project > Connect** and copy the **Session pooler** connection string. Replace its placeholder password with the project's database password. If the password is unknown, reset it in **Project Settings > Database**. Do not put the connection URI in GitHub or the browser.

## Render service settings

- Runtime: Docker
- Region: Singapore (closest Render region available to Supabase Mumbai)
- Branch: `main`
- Dockerfile: `./Dockerfile`
- Auto deploy: enabled after the first successful configuration

## Required Render environment variables

- `COURTFLOW_ENV=production`
- `JWT_SECRET`: a randomly generated value of at least 32 characters
- `DATABASE_URL`: Supabase Session pooler URI from the dashboard, with password included
- `COURTFLOW_BOOTSTRAP_ADMIN_EMAIL`: the intended initial administrator's email
- `COURTFLOW_BOOTSTRAP_ADMIN_PASSWORD`: unique password with at least 12 characters, letters and numbers
- `COURTFLOW_BOOTSTRAP_ADMIN_NAME`: optional; defaults to CourtFlow Administrator
- `GMAIL_EMAIL`: Gmail address used to deliver login and password-reset OTPs
- `GMAIL_APP_PASSWORD`: Gmail App Password (not the regular Gmail password)

After the first successful boot creates the administrator, remove `COURTFLOW_BOOTSTRAP_ADMIN_PASSWORD` and `COURTFLOW_BOOTSTRAP_ADMIN_EMAIL` from Render and redeploy. The created account remains in PostgreSQL. Keep the email sender settings configured or production email OTP cannot be delivered. Mobile demo OTP is disabled in production.

Optional variables:

- `SUPABASE_URL=https://<project-ref>.supabase.co`
- `SUPABASE_SERVICE_ROLE_KEY`: optional server-only Storage key; never expose in frontend code. When omitted, CourtFlow stores document bytes in the private PostgreSQL schema.
- `SUPABASE_STORAGE_BUCKET=courtflow-documents`
- `WEB_CONCURRENCY=1`

## Operational notes

- Use the Session pooler connection on IPv4-capable hosts. Require SSL.
- Keep the Supabase application schema private. The app's psycopg2 connection sets `search_path=courtflow_private,public`.
- Render free services can sleep; a cold start may take time. Confirm the service's available plan and current limits before treating it as always-on production.
- `GET /health` verifies application-to-database connectivity.
- Set up database backups before storing real case records.
- Run the full test suite and verify login, OTP email, all four roles, case access, hearing scheduling, file upload/download, messaging, and audit logs before real use.

## Security and data handling

CourtFlow contains sensitive legal and personal data. Do not use real case data until production credentials, access controls, RLS/schema exposure, backups, and document upload handling have been independently reviewed. The private schema is not API-exposed and `anon`/`authenticated` lack schema usage and table grants. The backend must use a server-side privileged database connection only.
