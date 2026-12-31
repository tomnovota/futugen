-- Every row depends only on one source file, its manifest entry and the HMAC key.
-- Rows are only inserted. The current version, matches and conflicts are computed
-- when queried, from messages with received_at <= known_at.
--
-- Times are UTC text written by db.to_utc_text. The fixed width makes text order
-- equal to time order, so SQL can compare them directly.
-- Columns ending in _raw keep the value as it arrived. Query logic must not use them, only show them.

CREATE TABLE IF NOT EXISTS message (
    message_id           TEXT PRIMARY KEY,  -- path in the manifest, e.g. 'hl7/0094.hl7'
    source               TEXT NOT NULL,     -- folder in the manifest path, e.g. 'hl7'
    native_id            TEXT,              -- ID given by the source, may repeat
    received_at          TEXT NOT NULL,     -- when the system learned it (manifest)
    created_at           TEXT,              -- when the source created it
    created_at_ambiguous INTEGER NOT NULL DEFAULT 0 CHECK (created_at_ambiguous IN (0, 1)),
    content_hmac         TEXT NOT NULL,     -- keyed fingerprint of the original file
    error                TEXT,              -- what could not be read, never the content;
                                            -- the message may still have usable rows
    CHECK (received_at GLOB '????-??-??T??:??:??.??????Z'),
    CHECK (created_at GLOB '????-??-??T??:??:??.??????Z')
) STRICT;

CREATE TABLE IF NOT EXISTS order_version (
    message_id          TEXT NOT NULL REFERENCES message,
    item_no             INTEGER NOT NULL,   -- position in the message, from 1
    order_id            TEXT NOT NULL,
    version_no          INTEGER,            -- NULL when the source has no version numbers
    state               TEXT NOT NULL CHECK (state IN ('active', 'ended', 'other')),
    status_raw          TEXT NOT NULL,
    patient_id          TEXT,               -- HMAC of the birth number, NULL = unknown
    hospital_patient_id TEXT,
    sukl_code           TEXT,               -- 7 characters, for comparing
    sukl_code_raw       TEXT,
    drug_name           TEXT,
    dosing              TEXT,
    route               TEXT,
    valid_from          TEXT,
    valid_to            TEXT,               -- NULL = no end, unless valid_to_unknown
    valid_to_unknown    INTEGER NOT NULL DEFAULT 0 CHECK (valid_to_unknown IN (0, 1)),
    recorded_at         TEXT,               -- entered in the source, not when we learned it
    PRIMARY KEY (message_id, item_no),
    CHECK (valid_from GLOB '????-??-??T??:??:??.??????Z'),
    CHECK (valid_to GLOB '????-??-??T??:??:??.??????Z'),
    CHECK (valid_to IS NULL OR valid_to_unknown = 0),
    CHECK (recorded_at GLOB '????-??-??T??:??:??.??????Z')
) STRICT;

CREATE TABLE IF NOT EXISTS administration_version (
    message_id          TEXT NOT NULL REFERENCES message,
    item_no             INTEGER NOT NULL,   -- position in the message, from 1
    record_id           TEXT NOT NULL,      -- unique only within one source
    version_no          INTEGER,            -- NULL when the source has no version numbers
    state               TEXT NOT NULL CHECK (state IN ('given', 'retracted', 'other')),
    status_raw          TEXT NOT NULL,
    patient_id          TEXT,               -- HMAC of the birth number, NULL = unknown
    order_id            TEXT,               -- no foreign key: the order may arrive later
    sukl_code           TEXT,               -- 7 characters, for comparing
    sukl_code_raw       TEXT,
    drug_name           TEXT,
    dose_value          TEXT,               -- text keeps the exact decimal that arrived
    dose_unit           TEXT,
    administered_at     TEXT,
    administered_at_raw TEXT,
    time_ambiguous      INTEGER NOT NULL DEFAULT 0 CHECK (time_ambiguous IN (0, 1)),
    note                TEXT,               -- birth numbers already removed
    PRIMARY KEY (message_id, item_no),
    CHECK (administered_at GLOB '????-??-??T??:??:??.??????Z')
) STRICT;
