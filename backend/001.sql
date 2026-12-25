CREATE TABLE admin (id INTEGER PRIMARY KEY CHECK(id=1), password TEXT NOT NULL);
CREATE TABLE sessions (digest TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE tokens (owner TEXT PRIMARY KEY, digest TEXT NOT NULL);
CREATE TABLE entries (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('node','http','tcp','docker','ai')),
    config TEXT NOT NULL,
    secret TEXT,
    revision TEXT NOT NULL,
    attempted REAL,
    state TEXT,
    since REAL,
    detail TEXT,
    good_at REAL,
    reading TEXT
);
