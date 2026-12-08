-- Restrict CourtFlow's private schema to server-side database roles only.
REVOKE ALL ON SCHEMA courtflow_private FROM PUBLIC, anon, authenticated;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA courtflow_private FROM anon, authenticated;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA courtflow_private FROM anon, authenticated;
GRANT USAGE ON SCHEMA courtflow_private TO postgres, service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA courtflow_private TO postgres, service_role;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA courtflow_private TO postgres, service_role;
