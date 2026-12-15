//! Stockage local du contrôleur (SQLite) : survit au redémarrage du conteneur.
//!
//! Pour l'instant, le compteur `seq` des rapports. Le tampon de rejeu (#14) viendra dans la même
//! base.

use std::path::Path;

use rusqlite::Connection;

pub const DB_FILE: &str = "edge.sqlite";

pub struct Store {
    conn: Connection,
}

impl Store {
    pub fn open(path: &Path) -> rusqlite::Result<Self> {
        let conn = Connection::open(path)?;
        conn.execute_batch(
            "PRAGMA journal_mode = WAL;
             PRAGMA synchronous = FULL;
             CREATE TABLE IF NOT EXISTS counter (
                 name  TEXT PRIMARY KEY,
                 value INTEGER NOT NULL
             );",
        )?;
        Ok(Self { conn })
    }

    /// Numéro du prochain rapport : 1, 2, 3… L'incrément est écrit avant la publication, donc un
    /// redémarrage ne réutilise jamais un numéro.
    pub fn next_seq(&self) -> rusqlite::Result<u64> {
        let seq: i64 = self.conn.query_row(
            "INSERT INTO counter (name, value) VALUES ('report_seq', 1)
             ON CONFLICT (name) DO UPDATE SET value = value + 1
             RETURNING value",
            [],
            |row| row.get(0),
        )?;
        Ok(seq.unsigned_abs())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    /// Dossier temporaire propre à un test, supprimé à la fin.
    struct TempDir(PathBuf);

    impl TempDir {
        fn new() -> Self {
            let dir = std::env::temp_dir().join(format!("orca-edge-{}", uuid::Uuid::new_v4()));
            std::fs::create_dir_all(&dir).unwrap();
            Self(dir)
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn seq_consecutifs() {
        let dir = TempDir::new();
        let store = Store::open(&dir.0.join(DB_FILE)).unwrap();
        let seqs: Vec<u64> = (0..3).map(|_| store.next_seq().unwrap()).collect();
        assert_eq!(seqs, [1, 2, 3]);
    }

    #[test]
    fn seq_consecutifs_apres_redemarrage() {
        let dir = TempDir::new();
        let path = dir.0.join(DB_FILE);
        {
            let store = Store::open(&path).unwrap();
            store.next_seq().unwrap();
            assert_eq!(store.next_seq().unwrap(), 2);
        }
        // Le conteneur redémarre : nouvelle connexion sur le même fichier.
        let store = Store::open(&path).unwrap();
        assert_eq!(store.next_seq().unwrap(), 3);
    }
}
