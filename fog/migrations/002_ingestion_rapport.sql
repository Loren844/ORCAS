-- Ingestion du Rapport de bassin (issue #9).
--
-- - `seq` et `boot_id` (bloc `identity` du rapport) : contrôle de séquence par bassin.
-- - `received_at` : réception par le fog en temps simulé, calculée à partir de `orca/sim/clock`.
--   Plus de `DEFAULT now()` (temps réel) : l'écart `received_at − window_end` doit mesurer le
--   retard de transmission en temps simulé, par exemple la durée d'une coupure pour un rapport
--   rejoué par le tampon de l'edge.
--
-- `tank_report` n'avait aucun écrivain avant cette migration : la table est vide, les colonnes
-- peuvent être ajoutées en NOT NULL.

ALTER TABLE tank_report
    ADD COLUMN seq     bigint NOT NULL CHECK (seq >= 1),
    ADD COLUMN boot_id uuid   NOT NULL;

ALTER TABLE tank_report ALTER COLUMN received_at DROP DEFAULT;
ALTER TABLE measurement_agg ALTER COLUMN received_at DROP DEFAULT;

-- Rechargement de l'état de séquence au démarrage du fog, et recherche d'un `seq` donné.
CREATE INDEX tank_report_seq_idx ON tank_report (tank, boot_id, seq);
