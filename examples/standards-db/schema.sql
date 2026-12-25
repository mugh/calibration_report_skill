-- Starter schema for a lab standards database (example only).
-- The skill does not require this schema or any database. Use it as a model if
-- you want to store standards data yourself; adapt names/types to your DBMS and
-- record the actual column mapping in user/standards_source.md.

CREATE TABLE standards (
    asset_id            TEXT PRIMARY KEY,      -- meter/asset identifier shown on reports
    name                TEXT NOT NULL,
    role                TEXT NOT NULL DEFAULT 'standard'
                        CHECK (role IN ('standard', 'environment')),
    unit                TEXT NOT NULL,
    range_max           REAL,                  -- optional max standard setpoint for drift formulas
    certificate_number  TEXT,
    due_date            DATE,
    allowed             TEXT NOT NULL DEFAULT 'Y'
                        CHECK (allowed IN ('Y', 'N')),
    traceability        TEXT,
    resolution          REAL,
    cert_u              REAL,
    cert_k              REAL,
    drift               TEXT,                  -- numeric bound or safe formula using reading/range
    uniformity          REAL,
    stability           REAL,
    correction_method   TEXT DEFAULT 'linear'
                        CHECK (correction_method IN ('linear', 'nearest')),
    function_name       TEXT                   -- optional profile function, e.g. counter_timer
);

CREATE TABLE standard_corrections (
    id          INTEGER PRIMARY KEY,
    asset_id    TEXT NOT NULL REFERENCES standards(asset_id),
    quantity    TEXT,                          -- measured quantity/range group, if shared
    setpoint    REAL NOT NULL,                 -- in the standard unit
    correction  REAL NOT NULL,                 -- in the standard unit
    UNIQUE (asset_id, quantity, setpoint)
);

CREATE TABLE cmc_scopes (
    id          INTEGER PRIMARY KEY,
    scope_code  TEXT NOT NULL,                 -- IK / method code
    input_type  TEXT,                          -- optional qualifier, e.g. TC Type J
    base_unit   TEXT NOT NULL,
    lo          REAL NOT NULL,
    hi          REAL NOT NULL,
    u           REAL NOT NULL,
    note        TEXT
);

CREATE TABLE documents (
    code        TEXT PRIMARY KEY,              -- e.g. IK-T002
    title       TEXT,
    revision    TEXT,                          -- e.g. 3
    valid_from  DATE
);

CREATE TABLE standard_channels (              -- optional per-channel field data
    id          INTEGER PRIMARY KEY,
    asset_id    TEXT NOT NULL REFERENCES standards(asset_id),
    channel     TEXT,
    channel_index INTEGER,
    setpoint    REAL,
    correction  REAL,
    uncertainty REAL,
    resolution  REAL,
    unit        TEXT
);

-- Example read-only queries the AI can adapt and record in
-- user/standards_source.md (never store credentials in the skill).
--
-- select asset_id, name, role, unit, range_max, certificate_number, due_date,
--        allowed, traceability, resolution, cert_u, cert_k, drift, uniformity,
--        stability, correction_method, function_name
-- from standards
-- where asset_id in (?, ?);
--
-- select setpoint, correction
-- from standard_corrections
-- where asset_id = ? and (quantity = ? or quantity is null)
-- order by setpoint;
--
-- select lo, hi, u, base_unit
-- from cmc_scopes
-- where scope_code = ? and (input_type = ? or input_type is null)
-- order by lo;
--
-- select revision
-- from documents
-- where code = ?;
