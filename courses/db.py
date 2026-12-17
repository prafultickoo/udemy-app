"""Postgres (with pgvector) access: schema, connection pool, small helpers."""
import os

from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS courses (
  id BIGINT PRIMARY KEY,
  title TEXT NOT NULL,
  url TEXT,
  image TEXT,
  enabled BOOLEAN NOT NULL DEFAULT TRUE,
  imported_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS lectures (
  id BIGINT PRIMARY KEY,
  course_id BIGINT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
  chapter TEXT,
  title TEXT NOT NULL,
  position INT NOT NULL DEFAULT 0,
  kind TEXT NOT NULL DEFAULT 'video'
);
CREATE TABLE IF NOT EXISTS chunks (
  id BIGSERIAL PRIMARY KEY,
  course_id BIGINT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
  lecture_id BIGINT NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
  start_sec INT,
  text TEXT NOT NULL,
  embedding vector(1536) NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_course_idx ON chunks (course_id);
CREATE INDEX IF NOT EXISTS lectures_course_idx ON lectures (course_id);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value JSONB NOT NULL);
"""

DEFAULT_SETTINGS = {"default_mode": "courses", "answer_model": "pt-everyday"}

pool: ConnectionPool | None = None


def _configure(conn):
    register_vector(conn)


def init():
    global pool
    with ConnectionPool(os.environ["DATABASE_URL"], min_size=1, max_size=1, open=True) as p:
        with p.connection() as conn:
            conn.execute(SCHEMA)
    pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=1, max_size=5, open=True,
                          configure=_configure, kwargs={"row_factory": dict_row})


def close():
    if pool:
        pool.close()


def conn():
    return pool.connection()


def get_settings() -> dict:
    with conn() as c:
        rows = c.execute("SELECT key, value FROM settings").fetchall()
    return {**DEFAULT_SETTINGS, **{r["key"]: r["value"] for r in rows}}


def save_settings(values: dict):
    from psycopg.types.json import Jsonb
    with conn() as c:
        for k, v in values.items():
            c.execute("INSERT INTO settings (key, value) VALUES (%s, %s) "
                      "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (k, Jsonb(v)))
