-- CourtFlow's application stores case document bytes in this non-exposed schema
-- when SUPABASE_SERVICE_ROLE_KEY is not configured for the private Storage bucket.
CREATE SCHEMA IF NOT EXISTS courtflow_private;
CREATE TABLE IF NOT EXISTS courtflow_private.document_blobs (
    stored_name VARCHAR(255) PRIMARY KEY,
    content BYTEA NOT NULL,
    content_type VARCHAR(255) NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL
);
REVOKE ALL ON SCHEMA courtflow_private FROM PUBLIC, anon, authenticated;
GRANT USAGE ON SCHEMA courtflow_private TO postgres, service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON courtflow_private.document_blobs TO postgres, service_role;
