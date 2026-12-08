<div align="center">

# COURTFLOW

### A modern, role-based court case tracking and workflow platform

**Bring case information, courtroom activity, legal teams, and case updates into one organized workspace.**

[![CI](https://github.com/vvlkcodes/CourtFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/vvlkcodes/CourtFlow/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Backend-Flask-000000?logo=flask)
![Database](https://img.shields.io/badge/Database-Supabase%20PostgreSQL-3FCF8E?logo=supabase&logoColor=white)
![Deployment](https://img.shields.io/badge/Deployment-Render-46E3B7?logo=render&logoColor=111111)

[**Open the Live Application**](https://courtflow-ddu5.onrender.com) · [Health Check](https://courtflow-ddu5.onrender.com/health) · [Deployment Guide](RENDER_DEPLOYMENT.md)

</div>

---

## Overview

CourtFlow is a Flask-based court case tracking and workflow application built around four user roles: **Administrator, Judge, Lawyer, and Client**. It provides role-aware dashboards and workflows for managing case information, hearings, documents, requests, communications, and updates.

The project combines a lightweight frontend with a Python backend and a PostgreSQL database hosted on Supabase. It can run locally with SQLite for development and is deployed as a Docker web service on Render.

> **Project status:** The live application is deployed. The four role accounts listed below are active test accounts. CourtFlow is still a project/prototype and should not be used for real legal records or confidential case data without an independent security, privacy, operational, and legal review.

## Live links

| Resource | Link |
|---|---|
| Live application | [courtflow-ddu5.onrender.com](https://courtflow-ddu5.onrender.com) |
| Application health | [courtflow-ddu5.onrender.com/health](https://courtflow-ddu5.onrender.com/health) |
| GitHub repository | [vvlkcodes/CourtFlow](https://github.com/vvlkcodes/CourtFlow) |
| Render deployment guide | [RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md) |
| GitHub Actions | [Workflow runs](https://github.com/vvlkcodes/CourtFlow/actions) |

The health endpoint checks whether the application can execute a database query. A healthy response looks like:

```json
{
  "status": "ok",
  "database_status": "ok",
  "database": "postgres"
}
```

## User roles and capabilities

| Role | Main responsibilities and available workflows |
|---|---|
| **Administrator** | Manage users, courts, and courtrooms; review case filings; assign cases; manage case visibility and status; view reports and audit logs. |
| **Judge** | Review assigned cases; schedule hearings; record proceedings; create and publish orders and judgments; update case status. |
| **Lawyer** | Work with accessible cases; respond to client-lawyer requests; prepare case summaries; request documents; communicate with clients; manage case-related updates. |
| **Client** | Register an account; submit case information; request legal representation; upload documents; communicate with a lawyer; track case activity and request certified copies. |

### Main application workflows

- **Case management:** case registration, case numbers, parties, assignments, status changes, and case timelines.
- **Hearing management:** hearing schedules, courtroom allocation, reminders, and cause-list information.
- **Court proceedings:** proceeding records, draft and published orders, and judgments.
- **Documents:** upload and retrieval of supported files, document requests, and certified-copy requests.
- **Communication:** lawyer requests, case messages, notifications, and read status.
- **Administration:** user management, court configuration, reporting, and audit history.
- **Public lookup:** search for cases marked public. Family and criminal categories are excluded from the public case endpoint.

## Test account directory

The following role accounts are currently present and active in the deployed Supabase database.

| Role | Login email |
|---|---|
| **Admin** | `vkartheek007@gmail.com` |
| **Judge** | `vkartheek007+judge@gmail.com` |
| **Lawyer** | `vkartheek007+lawyer@gmail.com` |
| **Client** | `vkartheek007+client@gmail.com` |

### How to sign in

1. Open the [CourtFlow application](https://courtflow-ddu5.onrender.com).
2. Enter the email for the role you want to test and that account's current password.
3. Choose **Email OTP**.
4. Retrieve the verification code from the account's email inbox and enter it in the application.
5. Complete sign-in before the code expires. Login OTPs are time-limited (5 minutes).

### Passwords and account recovery

**Passwords are deliberately not stored in this README or in GitHub.** This repository is public, and committing login passwords would expose the accounts to anyone who can view or clone the project.

To create or reset a role account's password:

1. On the login screen, choose **Forgot password**.
2. Enter the matching role email from the table above.
3. Select **Email** as the delivery method and request a reset code.
4. Enter the emailed code and choose a new password.
5. Use a password of at least 12 characters containing letters and numbers.

Use a password manager to keep the four passwords. Do not reuse the administrator password for the other roles. Production mobile/demo OTP is disabled; use email verification.

> These are shared test accounts for evaluating the role-based interfaces. Do not use them for real legal matters or store confidential case information in them.

## Technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12, Flask, Gunicorn |
| Frontend | HTML, CSS, vanilla JavaScript |
| Database | Supabase PostgreSQL |
| Local development database | SQLite |
| Database driver | psycopg2 |
| Authentication | Werkzeug password hashing, JWT access/refresh sessions, email OTP |
| File/document support | Server-side document storage; optional private Supabase Storage |
| PDF generation | ReportLab |
| Containerization | Docker, Docker Compose |
| Hosting | Render |
| Email delivery | Brevo transactional email API over HTTPS; local/paid-host Gmail SMTP fallback |
| CI | GitHub Actions, pytest, Node.js syntax check, Docker build |

## Architecture

```mermaid
flowchart TD
    A[Administrator / Judge / Lawyer / Client] --> B[Browser UI]
    B --> C[Flask application on Render]
    C --> D[Authentication and role checks]
    D --> E[(Supabase PostgreSQL)]
    C --> F[Brevo HTTPS email API]
    F --> A
    C --> G[Private document storage]
    G --> E
```

The application uses a server-side PostgreSQL connection. Application tables are stored in the private `courtflow_private` schema; do not expose that schema through the Supabase Data API. If optional Supabase Storage credentials are not configured, document bytes are stored in the private PostgreSQL document store.

## Repository structure

```text
CourtFlow/
├── app.py                     # Flask application, routes, and core workflows
├── reminders.py               # Hearing reminder runner
├── requirements.txt           # Runtime dependencies
├── requirements-dev.txt       # Test and development dependencies
├── Dockerfile                 # Production container
├── docker-compose.yml         # Local container workflow
├── .env.example               # Environment variable template
├── RENDER_DEPLOYMENT.md       # Render + Supabase deployment guide
├── schema_mysql.sql           # MySQL schema
├── static/                    # CSS, JavaScript, and static assets
├── templates/                 # HTML templates
├── supabase/
│   └── migrations/            # PostgreSQL schema and security migrations
├── tests/                     # Security, workflow, and regression tests
└── .github/
    └── workflows/
        └── ci.yml             # Continuous integration
```

## Run locally

### 1. Clone the repository

```bash
git clone https://github.com/vvlkcodes/CourtFlow.git
cd CourtFlow
```

### 2. Create and activate a virtual environment

**Windows PowerShell**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
python -m pip install -r requirements-dev.txt
```

### 4. Configure environment variables

Copy `.env.example` to `.env` and generate a unique `JWT_SECRET` with at least 32 characters.

- Local development defaults to SQLite when `DATABASE_URL` is empty.
- For PostgreSQL, apply the SQL migrations under `supabase/migrations/` and configure a server-side database connection string.
- Configure Gmail SMTP values only when you need email OTP delivery locally.
- Never commit the real `.env` file.

### 5. Start CourtFlow

```bash
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000).

## Production deployment

CourtFlow is deployed with **Render + Supabase**.

- Render runs the Docker image from the `main` branch.
- Supabase hosts the PostgreSQL database in the `ap-south-1` region.
- The Render service uses the Supabase Session Pooler connection (port 5432) with SSL.
- The production service is available in the Singapore Render region.
- The deployment health endpoint is `GET /health`.

For exact setup steps and required variables, see [RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md).

### Important production environment variables

| Variable | Purpose |
|---|---|
| `COURTFLOW_ENV` | Set to `production` on the hosted service. |
| `JWT_SECRET` | Unique random secret, at least 32 characters. |
| `DATABASE_URL` | Supabase PostgreSQL Session Pooler URI. |
| `BREVO_API_KEY` | Brevo transactional email API key; keep it secret. |
| `BREVO_SENDER_EMAIL` | Verified sender email address registered in Brevo. |
| `BREVO_SENDER_NAME` | Optional sender display name; defaults to CourtFlow. |
| `GMAIL_EMAIL` / `GMAIL_APP_PASSWORD` | Optional local-development or paid-host SMTP fallback; not used on Render Free. |
| `WEB_CONCURRENCY` | Gunicorn worker count; currently set to `1`. |
| `SUPABASE_URL` | Optional; enables Supabase Storage integration when paired with the service-role key. |
| `SUPABASE_SERVICE_ROLE_KEY` | Optional server-only Supabase Storage key. Never place it in frontend code. |
| `SUPABASE_STORAGE_BUCKET` | Private storage bucket name; defaults to `courtflow-documents`. |

The initial administrator bootstrap variable values have been cleared after the first administrator was created. Keep them empty; do not add them or any other secrets to this repository.

### Configure zero-cost transactional email

Render Free blocks outbound SMTP ports. CourtFlow therefore sends production login and password-reset codes through the **Brevo transactional email API over HTTPS**.

1. Create a free Brevo account at [brevo.com](https://www.brevo.com/).
2. In **Settings → Senders & IP**, add the sender email address and complete its email verification.
3. Create a Brevo API key in the Brevo dashboard.
4. In Render, add `BREVO_API_KEY` and `BREVO_SENDER_EMAIL`. Set `BREVO_SENDER_NAME` to `CourtFlow` if desired.
5. Redeploy and test both login OTP and password-reset email delivery.

Brevo currently lists 300 sends per day on its free plan; free-plan messages include Brevo branding. Check the [current free-plan limits](https://help.brevo.com/hc/en-us/articles/208580669-FAQs-What-are-the-limits-of-the-Free-plan) before relying on the quota. Free sender addresses such as Gmail cannot be domain-authenticated; Brevo may replace the visible sender domain with a Brevo-managed domain. A custom domain you control is needed for stable branded sender identity and proper domain authentication. See the [transactional email API guide](https://developers.brevo.com/docs/send-a-transactional-email) for the API contract.

## Security and data handling

- Keep `.env`, database URLs, passwords, API keys, JWT secrets, and Gmail App Passwords out of Git.
- Use a unique, long `JWT_SECRET` in each environment.
- Keep `courtflow_private` out of the Supabase Data API; the backend uses a server-side database connection.
- Production email OTP uses the Brevo HTTPS API; mobile demo OTP is disabled. Render Free blocks outbound SMTP ports, so production must use the API path.
- Password reset and login verification use email OTP codes with a five-minute lifetime.
- The application enforces role checks in its Flask routes and sets browser security headers.
- The maximum accepted upload size is 10 MB. Supported document extensions are PDF, DOC, DOCX, JPG, JPEG, and PNG.
- Configure database backups before storing important data.
- Render's free web service may sleep when idle; allow for a cold start when opening the app.

**Legal-data warning:** CourtFlow is a software project, not a certified court record system. Do not enter real client data, case documents, personally identifiable information, or confidential legal material until access controls, database privileges, backups, retention, email delivery, privacy requirements, and operational security have been independently reviewed.

## Tests and continuous integration

Run the test suite locally:

```bash
python -m pytest -q
```

The GitHub Actions workflow runs on pushes and pull requests targeting `main`. It performs:

1. Python module compilation.
2. Regression, security, and workflow tests using pytest.
3. Frontend JavaScript syntax validation with `node --check static/app.js`.
4. Production Docker image build.

A successful CI run validates the automated checks; it does not replace manual end-to-end testing of email delivery, all four roles, database permissions, uploads, and deployed workflows.

## Operational checklist

- [ ] Confirm [`/health`](https://courtflow-ddu5.onrender.com/health) reports database status `ok`.
- [ ] Sign in separately as Admin, Judge, Lawyer, and Client.
- [ ] Verify email OTP delivery and password recovery for each test account.
- [ ] Exercise case creation, assignment, and role-based access.
- [ ] Test hearing scheduling and proceedings.
- [ ] Test document upload and retrieval.
- [ ] Test client-lawyer requests and case messaging.
- [ ] Review audit logs and notification behavior.
- [ ] Confirm database backups and secret rotation before any production-like use.

---

<div align="center">

**CourtFlow** · Organize cases. Coordinate people. Track every step.

Built with Python, Flask, PostgreSQL, and care for secure workflows.

</div>
