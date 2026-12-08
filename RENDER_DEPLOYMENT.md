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
- `BREVO_API_KEY`: Brevo transactional email API key (HTTPS)
- `BREVO_SENDER_EMAIL`: sender email address registered and verified in Brevo
- `BREVO_SENDER_NAME`: optional sender display name; defaults to CourtFlow

After the first successful boot creates the administrator, clear the values of `COURTFLOW_BOOTSTRAP_ADMIN_PASSWORD`, `COURTFLOW_BOOTSTRAP_ADMIN_EMAIL`, and `COURTFLOW_BOOTSTRAP_ADMIN_NAME` in Render. The created account remains in PostgreSQL. Keep the Brevo API key and verified sender settings configured or production email OTP cannot be delivered. Mobile demo OTP is disabled in production. Render Free blocks SMTP ports 25, 465, and 587, so CourtFlow uses the Brevo HTTPS endpoint. Gmail SMTP remains an optional local-development fallback only.

Optional variables:

- `SUPABASE_URL=https://<project-ref>.supabase.co`
- `SUPABASE_SERVICE_ROLE_KEY`: optional server-only Storage key; never expose in frontend code. When omitted, CourtFlow stores document bytes in the private PostgreSQL schema.
- `SUPABASE_STORAGE_BUCKET=courtflow-documents`
- `WEB_CONCURRENCY=1`

## Brevo transactional email setup

1. Create a free Brevo account.
2. Add a sender using the email address CourtFlow should send from, then complete the sender verification email.
3. Generate an API key in Brevo.
4. Add `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`, and optionally `BREVO_SENDER_NAME` to the Render service environment.
5. Redeploy and verify both login OTP and password-reset email delivery. Never place the API key in GitHub or frontend code.

Brevo documents the [transactional email endpoint](https://developers.brevo.com/docs/send-a-transactional-email) and currently lists 300 sends/day on its free plan; the free tier adds Brevo branding. Confirm the [current quota](https://help.brevo.com/hc/en-us/articles/208580669-FAQs-What-are-the-limits-of-the-Free-plan) before use. Free addresses such as Gmail cannot be domain-authenticated; Brevo may rewrite the visible sender domain to a Brevo-managed domain. A custom domain you control is needed for stable branded sender identity and domain authentication.

## Operational notes

- Use the Session pooler connection on IPv4-capable hosts. Require SSL.
- Keep the Supabase application schema private. The app's psycopg2 connection sets `search_path=courtflow_private,public`.
- Render free services can sleep; a cold start may take time. Confirm the service's available plan and current limits before treating it as always-on production.
- `GET /health` verifies application-to-database connectivity.
- Set up database backups before storing real case records.
- Run the full test suite and verify login, OTP email, all four roles, case access, hearing scheduling, file upload/download, messaging, and audit logs before real use.

## Security and data handling

CourtFlow contains sensitive legal and personal data. Do not use real case data until production credentials, access controls, RLS/schema exposure, backups, and document upload handling have been independently reviewed. The private schema is not API-exposed and `anon`/`authenticated` lack schema usage and table grants. The backend must use a server-side privileged database connection only.
