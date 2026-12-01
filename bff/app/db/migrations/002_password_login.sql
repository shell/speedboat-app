-- Sign-in moves from an external IdP to email + password held here.
-- IdP-minted sessions cannot be resumed (no refresh token from now on), so they all end.
DELETE FROM sessions;

ALTER TABLE sessions
    DROP COLUMN role,
    DROP COLUMN idp_session_id,
    DROP COLUMN refresh_token_enc,
    DROP COLUMN refresh_token_nonce,
    DROP COLUMN kek_version,
    DROP COLUMN revalidate_at;

ALTER TABLE orgs DROP COLUMN external_id;
ALTER TABLE users DROP COLUMN external_id;

-- Emails are stored lower-cased; login lower-cases its input. NULL hash: the account cannot sign in.
UPDATE users SET email = lower(email);
ALTER TABLE users ADD CONSTRAINT users_email_key UNIQUE (email);
ALTER TABLE users ADD COLUMN password_hash text;
