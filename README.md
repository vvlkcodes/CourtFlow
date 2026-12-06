# CourtFlow

CourtFlow is a Flask-based court case tracking and workflow application with role-based screens for Clients, Lawyers, Judges and Administrators.

## Stack

- Python 3.12, Flask and Gunicorn
- Vanilla JavaScript, HTML and CSS
- Supabase PostgreSQL for application data
- Supabase private schema for case records and server-side document storage
- Render Docker web service

## Local development

1. Create a virtual environment and install `requirements.txt`.
2. Copy `.env.example` to `.env` and set a random `JWT_SECRET` of at least 32 characters.
3. Leave `COURTFLOW_ENV=development` to use local SQLite, or configure a PostgreSQL database after applying the migrations in `supabase/migrations/`.
4. Run `python app.py`.

## Production deployment

See [RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md). Production must use PostgreSQL or MySQL; ephemeral Render filesystem SQLite is intentionally rejected. The Supabase application tables are in the unexposed `courtflow_private` schema. The Flask connection sets `search_path=courtflow_private,public`; don't expose this schema through the Supabase Data API.

## Security notes

- Never commit `.env`, credentials, tokens, database URLs or private keys.
- Use a unique long random `JWT_SECRET` in Render.
- Set the one-time first-administrator bootstrap environment variables in Render; remove the password after the first admin is created.
- Email OTP requires Gmail SMTP credentials (App Password); production mobile demo OTP is disabled.
- Document bytes are stored server-side in the private Supabase schema unless private Supabase Storage credentials are configured.
- CourtFlow's Flask authorization layer checks case access and role permissions. Supabase `anon` and `authenticated` roles have no usage privileges on `courtflow_private`.

## Tests

Run `pip install -r requirements-dev.txt -r requirements.txt` then `pytest -q`. A successful build is not a substitute for these application tests or deployment smoke tests.
