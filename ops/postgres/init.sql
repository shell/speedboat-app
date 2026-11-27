-- Runs once on first init of the data directory (owner role/db come from POSTGRES_USER/POSTGRES_DB).
CREATE ROLE app_user WITH LOGIN PASSWORD 'app_user' NOBYPASSRLS;
CREATE DATABASE speedboat_test;
