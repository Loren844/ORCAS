-- Moteur d'alertes et API de commande (issue #15).
--
-- - `alert` : une ligne par alerte, c'est-à-dire par cause et par bassin, avec son cycle de vie
--   OUVERTE → ACQUITTEE → CLOSE. L'index unique partiel garantit qu'une cause n'a qu'une alerte
--   non close (anti-répétition, EX-A06).
-- - `alert_event` devient le journal des alertes reçues de l'edge (clé d'idempotence
--   `(tank, type, ts)`, `type` portant la cause) ; son cycle de vie passe dans `alert`.
-- - `command` : `issued_at` et `ttl_s` (anti-rejeu côté edge), statut de suivi par le fog et valeur
--   réellement appliquée.
--
-- Tous les horodatages sont en temps simulé : plus de `DEFAULT now()`.
-- `alert_event` et `command` n'avaient aucun écrivain avant cette migration : elles sont vides.

CREATE TABLE alert (
    id              uuid        PRIMARY KEY,
    tank            text        NOT NULL,
    cause           text        NOT NULL,
    source          text        NOT NULL CHECK (source IN ('edge', 'fog')),
    severity        text        NOT NULL CHECK (severity IN ('critique', 'majeure', 'information')),
    status          text        NOT NULL CHECK (status IN ('OUVERTE', 'ACQUITTEE', 'CLOSE')),
    message         text        NOT NULL,
    detail          jsonb,
    opened_at       timestamptz NOT NULL,
    last_seen_at    timestamptz NOT NULL,
    last_emitted_at timestamptz NOT NULL,
    occurrences     integer     NOT NULL CHECK (occurrences >= 1),
    resolved_at     timestamptz,
    acknowledged_at timestamptz,
    acknowledged_by text,
    closed_at       timestamptz
);

-- Une cause = une alerte tant qu'elle n'est pas close.
CREATE UNIQUE INDEX alert_cause_idx ON alert (tank, cause) WHERE status <> 'CLOSE';
CREATE INDEX alert_tank_idx ON alert (tank, opened_at DESC);

DROP INDEX alert_event_open_idx;
ALTER TABLE alert_event
    DROP COLUMN status,
    DROP COLUMN acknowledged_at,
    DROP COLUMN acknowledged_by,
    DROP COLUMN closed_at,
    ADD COLUMN active   boolean NOT NULL DEFAULT true,
    ADD COLUMN alert_id uuid REFERENCES alert (id);
ALTER TABLE alert_event ALTER COLUMN received_at DROP DEFAULT;

ALTER TABLE command RENAME COLUMN requested_at TO issued_at;
ALTER TABLE command
    ADD COLUMN ttl_s         integer NOT NULL CHECK (ttl_s > 0),
    ADD COLUMN status        text    NOT NULL DEFAULT 'pending'
                             CHECK (status IN ('pending', 'accepted', 'clipped', 'refused',
                                               'expired', 'failed')),
    ADD COLUMN applied_value jsonb;
ALTER TABLE command ADD CONSTRAINT command_mode_check CHECK (mode IN ('AUTO', 'MANUEL'));

CREATE INDEX command_pending_idx ON command (issued_at) WHERE status = 'pending';
