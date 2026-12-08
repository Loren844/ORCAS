-- Schéma initial du serveur de parc.
--
-- Deux familles de stockage dans une même instance TimescaleDB (docs/adr/timescaledb-series-et-
-- relationnel.md) :
--   - séries temporelles (hypertables) : mesures, rapports de bassin, agrégats ;
--   - relationnel : profils, bassins, alertes, commandes, configurations.
--
-- Écritures du fog : `INSERT … ON CONFLICT DO NOTHING` sur les clés primaires ci-dessous, qui sont
-- les clés d'idempotence de docs/contracts/mqtt-topics.md. Un message rejoué par le tampon de
-- l'edge est donc sans effet.
--
-- Pas de clé étrangère depuis les séries vers `tank` : une mesure d'un bassin encore inconnu du
-- fog doit être conservée, pas rejetée.

-- Déjà créée par l'image timescale/timescaledb ; sans effet dans ce cas.
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- ---------------------------------------------------------------------------------------------
-- Relationnel
-- ---------------------------------------------------------------------------------------------

CREATE TABLE profile (
    id    text PRIMARY KEY,
    label text NOT NULL
);

-- Les trois profils du rapport Data (§2.3). Les seuils sont dans config/profiles.yaml.
INSERT INTO profile (id, label) VALUES
    ('A', 'Récifal tropical'),
    ('B', 'Eau douce tropicale'),
    ('C', 'Tempéré méditerranéen');

CREATE TABLE tank (
    id         text PRIMARY KEY CHECK (id ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    site       text NOT NULL CHECK (site ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    profile_id text NOT NULL REFERENCES profile (id),
    label      text,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Configuration versionnée d'un bassin (flux F4). `EN_ATTENTE` tant que le contrôleur n'a pas
-- confirmé l'application de la version.
CREATE TABLE tank_config (
    tank         text        NOT NULL,
    version      integer     NOT NULL,
    payload      jsonb       NOT NULL,
    status       text        NOT NULL DEFAULT 'EN_ATTENTE'
                 CHECK (status IN ('EN_ATTENTE', 'CONFIRMEE')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    confirmed_at timestamptz,
    PRIMARY KEY (tank, version)
);

-- Alertes locales (topic alert/{severity}) et leur cycle de vie : ouverte, acquittée, close.
CREATE TABLE alert_event (
    tank            text        NOT NULL,
    type            text        NOT NULL,
    ts              timestamptz NOT NULL,
    severity        text        NOT NULL CHECK (severity IN ('critique', 'majeure', 'information')),
    status          text        NOT NULL DEFAULT 'OUVERTE'
                    CHECK (status IN ('OUVERTE', 'ACQUITTEE', 'CLOSE')),
    detail          jsonb,
    received_at     timestamptz NOT NULL DEFAULT now(),
    acknowledged_at timestamptz,
    acknowledged_by text,
    closed_at       timestamptz,
    PRIMARY KEY (tank, type, ts)
);

CREATE INDEX alert_event_open_idx ON alert_event (tank, ts DESC) WHERE status <> 'CLOSE';

-- Commandes d'actionneur (flux F3) et leur accusé de réception.
-- `id` est l'identifiant de corrélation du message de commande.
CREATE TABLE command (
    id           text        PRIMARY KEY,
    tank         text        NOT NULL,
    actuator     text        NOT NULL,
    mode         text,
    value        jsonb,
    requested_by text        NOT NULL,
    requested_at timestamptz NOT NULL,
    result       text        CHECK (result IN ('accepted', 'clipped', 'refused')),
    reason       text,
    acked_at     timestamptz
);

CREATE INDEX command_tank_idx ON command (tank, requested_at DESC);

-- ---------------------------------------------------------------------------------------------
-- Séries temporelles
-- ---------------------------------------------------------------------------------------------

-- Mesure brute publiée par le contrôleur v0 sur orca/{site}/{tank}/measurement/{quantity}.
-- Provisoire : dès que le contrôleur publie des agrégats, ce topic porte `measurement_agg`.
-- `value` est NULL quand le capteur est en défaut (sentinelle).
CREATE TABLE measurement (
    tank        text             NOT NULL,
    sensor      text             NOT NULL,
    ts          timestamptz      NOT NULL,
    quantity    text             NOT NULL,
    value       double precision,
    unit        text             NOT NULL,
    received_at timestamptz      NOT NULL DEFAULT now(),
    PRIMARY KEY (tank, sensor, ts)
);

SELECT create_hypertable('measurement', 'ts', chunk_time_interval => INTERVAL '1 day');

-- Rapport de bassin complet (topic report, schéma docs/contracts/rapport-de-bassin.schema.json).
-- Les champs utiles aux requêtes sont extraits en colonnes ; le rapport entier reste dans `report`.
CREATE TABLE tank_report (
    tank           text        NOT NULL,
    window_start   timestamptz NOT NULL,
    window_end     timestamptz NOT NULL,
    received_at    timestamptz NOT NULL DEFAULT now(),
    site           text        NOT NULL,
    schema_version integer     NOT NULL,
    config_version integer     NOT NULL,
    clock_synced   boolean     NOT NULL,
    state_level    text        NOT NULL
                   CHECK (state_level IN ('NOMINAL', 'SURVEILLANCE', 'ALERTE', 'CRITIQUE')),
    degraded       boolean     NOT NULL,
    mode           text        CHECK (mode IN ('AUTO', 'MANUEL')),
    report         jsonb       NOT NULL,
    PRIMARY KEY (tank, window_start)
);

SELECT create_hypertable('tank_report', 'window_start', chunk_time_interval => INTERVAL '7 days');

-- Agrégat 5 min d'une grandeur : le bloc `aggregates` du rapport, une ligne par grandeur.
CREATE TABLE measurement_agg (
    tank         text             NOT NULL,
    quantity     text             NOT NULL,
    window_start timestamptz      NOT NULL,
    received_at  timestamptz      NOT NULL DEFAULT now(),
    mean         double precision,
    min          double precision,
    max          double precision,
    std          double precision,
    n_valid      integer          NOT NULL,
    n_rejected   integer          NOT NULL,
    quality      text             NOT NULL
                 CHECK (quality IN ('VALIDE', 'SUSPECTE', 'INTERPOLEE', 'INVALIDE')),
    reason       text,
    PRIMARY KEY (tank, quantity, window_start)
);

SELECT create_hypertable('measurement_agg', 'window_start', chunk_time_interval => INTERVAL '7 days');

-- Rétention de 90 jours pour les agrégats 5 min au fog (rapport Data, §3.4).
SELECT add_retention_policy('tank_report', INTERVAL '90 days', if_not_exists => true);
SELECT add_retention_policy('measurement_agg', INTERVAL '90 days', if_not_exists => true);
