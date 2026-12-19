//! Contrôleur de bassin ORCA (edge).
//!
//! Interroge chaque capteur en Modbus TCP à sa période propre (temps simulé), prétraite et
//! qualifie les mesures (P3 à P7), les agrège sur 5 minutes (P9) et publie le Rapport de bassin,
//! seul format de données du contrôleur. Signale sa présence, avec un *Last Will*.

mod acl;
mod aggregate;
mod clock;
mod config;
mod filter;
mod fusion;
mod modbus;
mod pipeline;
mod quality;
mod report;
mod schedule;
mod store;

use std::process::ExitCode;
use std::time::{Duration, Instant};

use rumqttc::{AsyncClient, Event, LastWill, MqttOptions, Packet, QoS};
use tokio::sync::watch;
use tokio::time::{MissedTickBehavior, interval, sleep};
use tracing_subscriber::EnvFilter;

use crate::acl::SENSORS;
use crate::aggregate::{Aggregator, Window};
use crate::clock::{ClockRef, SimClock, clock_topic, wall_now};
use crate::config::Config;
use crate::modbus::ModbusClient;
use crate::pipeline::{Pipeline, Reading, Sample};
use crate::quality::Quality;
use crate::report::{Identity, Report};
use crate::schedule::Schedule;
use crate::store::{DB_FILE, Store};

/// Référence d'horloge reçue, avec l'instant monotone et l'heure système de sa réception.
type ClockUpdate = Option<(ClockRef, Instant, f64)>;

#[tokio::main]
async fn main() -> ExitCode {
    let config = match Config::from_env() {
        Ok(config) => config,
        Err(e) => {
            eprintln!("configuration invalide : {e}");
            return ExitCode::FAILURE;
        }
    };
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_new(&config.log_level).unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .init();
    tracing::info!(site = %config.site, tank = %config.tank, "démarrage du contrôleur");

    run(config).await
}

/// État de l'acquisition d'un bassin.
struct Controller {
    config: Config,
    modbus: ModbusClient,
    mqtt: AsyncClient,
    clock: SimClock,
    schedule: Schedule,
    pipeline: Pipeline,
    aggregator: Aggregator,
    store: Store,
    boot_id: String,
}

async fn run(config: Config) -> ExitCode {
    let store = match std::fs::create_dir_all(&config.data_dir)
        .map_err(|e| e.to_string())
        .and_then(|()| Store::open(&config.data_dir.join(DB_FILE)).map_err(|e| e.to_string()))
    {
        Ok(store) => store,
        Err(e) => {
            tracing::error!(dir = %config.data_dir.display(), error = %e, "base locale inaccessible");
            return ExitCode::FAILURE;
        }
    };
    let boot_id = uuid::Uuid::new_v4().to_string();
    tracing::info!(%boot_id, "identifiant de démarrage");

    let (clock_tx, mut clock_rx) = watch::channel::<ClockUpdate>(None);
    let mqtt = connect_mqtt(&config, clock_tx);
    let mut controller = Controller {
        modbus: ModbusClient::new(
            config.modbus_host.clone(),
            config.modbus_port,
            config.modbus_unit_id,
            config.modbus_timeout,
        ),
        mqtt,
        clock: SimClock::unsynced(Instant::now(), wall_now()),
        schedule: Schedule::for_sensors(&SENSORS, config.nh3_watch_mg_l),
        pipeline: Pipeline::new(&SENSORS),
        aggregator: Aggregator::default(),
        store,
        boot_id,
        config,
    };

    let mut ticker = interval(controller.config.tick);
    ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
    let shutdown = shutdown_signal();
    tokio::pin!(shutdown);

    loop {
        tokio::select! {
            _ = ticker.tick() => controller.acquire().await,
            Ok(()) = clock_rx.changed() => {
                let update = *clock_rx.borrow_and_update();
                if let Some((r, received, wall)) = update {
                    controller.sync_clock(r, received, wall);
                }
            }
            () = &mut shutdown => break,
        }
    }

    tracing::info!("arrêt du contrôleur");
    // Le Last Will n'est pas envoyé sur une déconnexion volontaire : on publie l'absence nous-mêmes.
    let topic = presence_topic(&controller.config.site, &controller.config.tank);
    let mqtt = &controller.mqtt;
    if let Err(e) = mqtt
        .publish(topic, QoS::AtLeastOnce, true, presence_payload(false))
        .await
    {
        tracing::debug!(error = %e, "présence hors ligne non publiée");
    }
    if let Err(e) = mqtt.disconnect().await {
        tracing::debug!(error = %e, "déconnexion MQTT");
    }
    // Laisse la boucle MQTT envoyer la présence et la déconnexion.
    sleep(Duration::from_millis(500)).await;
    ExitCode::SUCCESS
}

impl Controller {
    fn sync_clock(&mut self, r: ClockRef, received: Instant, wall: f64) {
        let first = !self.clock.is_synced();
        self.clock.sync(r, received, wall);
        // Le temps simulé a pu sauter : on reprend l'échéancier à zéro.
        self.schedule.reset();
        tracing::info!(factor = r.factor, first, "horloge simulée synchronisée");
    }

    /// Lit les capteurs dus, prétraite et qualifie les mesures.
    async fn acquire(&mut self) {
        let now = Instant::now();
        let sim_now = self.clock.now(now);
        if let Some(window) = self.aggregator.flush(sim_now) {
            self.publish_report(window);
        }
        let due = self.schedule.due(sim_now);
        if due.is_empty() {
            return;
        }

        let mut readings = Vec::with_capacity(due.len());
        for &i in &due {
            let sensor = &SENSORS[i];
            let raw = match self.modbus.read_input_register(sensor.address).await {
                Ok(raw) => Some(raw),
                Err(e) => {
                    tracing::warn!(sensor = sensor.id, error = %e, "lecture impossible");
                    None
                }
            };
            readings.push(Reading { sensor: i, raw });
        }

        let timestamp = match self.clock.stamp(now) {
            Ok(ts) => ts,
            Err(e) => {
                tracing::warn!(error = %e, "mesures rejetées");
                for &i in &due {
                    self.schedule.done(i, sim_now, None);
                }
                return;
            }
        };

        let (samples, events) = self.pipeline.process(timestamp, &readings);
        for sample in &samples {
            for probe in &sample.sensors {
                let index = SENSORS.iter().position(|s| s.id == probe.sensor);
                if let Some(i) = index {
                    self.schedule.done(i, sim_now, probe.value);
                }
            }
            log_sample(sample);
            if let Some(window) = self.aggregator.push(sample) {
                self.publish_report(window);
            }
        }
        for event in events {
            tracing::warn!(?event, "événement");
        }
    }

    /// Publie le Rapport de bassin d'une fenêtre close. Le numéro `seq` est écrit en base avant
    /// l'envoi : un redémarrage ne le réutilise jamais.
    fn publish_report(&self, window: Window) {
        let seq = match self.store.next_seq() {
            Ok(seq) => seq,
            Err(e) => {
                tracing::error!(error = %e, "numéro de rapport indisponible, rapport abandonné");
                return;
            }
        };
        let report = Report::new(
            Identity {
                site: self.config.site.clone(),
                tank: self.config.tank.clone(),
                config_version: 0,
                seq,
                boot_id: self.boot_id.clone(),
            },
            window,
        );
        tracing::info!(
            seq,
            start = %report.window.start,
            quantities = report.aggregates.len(),
            degraded = report.state.degraded,
            "rapport de bassin"
        );
        let topic = report::topic(&self.config.site, &self.config.tank);
        let payload = serde_json::to_vec(&report).expect("rapport sérialisable");
        // `try_publish` : un broker injoignable ne doit jamais bloquer l'acquisition.
        if let Err(e) = self
            .mqtt
            .try_publish(&topic, QoS::AtMostOnce, false, payload)
        {
            tracing::warn!(%topic, error = %e, "publication abandonnée");
        }
    }
}

fn log_sample(sample: &Sample) {
    let reason = sample.reason.map(|r| r.label());
    if sample.quality == Quality::Valide {
        tracing::debug!(quantity = sample.quantity, value = sample.value, "mesure");
    } else {
        tracing::info!(
            quantity = sample.quantity,
            value = sample.value,
            quality = ?sample.quality,
            reason,
            "mesure non valide"
        );
    }
}

/// Client MQTT ; sa boucle d'événements tourne en tâche de fond et se reconnecte seule. Elle
/// s'abonne à l'horloge simulée à chaque connexion et transmet les références reçues.
fn connect_mqtt(config: &Config, clock_tx: watch::Sender<ClockUpdate>) -> AsyncClient {
    let client_id = format!("orca-edge-{}-{}", config.site, config.tank);
    let mut options = MqttOptions::new(client_id, &config.mqtt_host, config.mqtt_port);
    options.set_keep_alive(Duration::from_secs(30));
    let presence = presence_topic(&config.site, &config.tank);
    let clock = clock_topic(&config.tank);
    options.set_last_will(LastWill::new(
        &presence,
        presence_payload(false),
        QoS::AtLeastOnce,
        true,
    ));

    let (client, mut eventloop) = AsyncClient::new(options, 64);
    let subscriber = client.clone();
    let broker = format!("{}:{}", config.mqtt_host, config.mqtt_port);
    tokio::spawn(async move {
        loop {
            match eventloop.poll().await {
                Ok(Event::Incoming(Packet::ConnAck(_))) => {
                    tracing::info!(%broker, "connecté au broker MQTT");
                    if let Err(e) = subscriber.try_subscribe(&clock, QoS::AtLeastOnce) {
                        tracing::warn!(error = %e, "abonnement à l'horloge impossible");
                    }
                    let online = presence_payload(true);
                    if let Err(e) =
                        subscriber.try_publish(&presence, QoS::AtLeastOnce, true, online)
                    {
                        tracing::warn!(error = %e, "présence non publiée");
                    }
                }
                Ok(Event::Incoming(Packet::Publish(p)))
                    if p.topic == clock && p.payload.is_empty() =>
                {
                    // Référence retirée (défaut d'horloge) : on garde la dernière reçue.
                    tracing::warn!(topic = %clock, "horloge simulée retirée");
                }
                Ok(Event::Incoming(Packet::Publish(p))) if p.topic == clock => {
                    let received = Instant::now();
                    match ClockRef::parse(&p.payload) {
                        Ok(r) => {
                            let _ = clock_tx.send(Some((r, received, wall_now())));
                        }
                        Err(e) => tracing::warn!(error = %e, "horloge ignorée"),
                    }
                }
                Ok(_) => {}
                Err(e) => {
                    tracing::warn!(%broker, error = %e, "broker MQTT injoignable, nouvel essai");
                    sleep(Duration::from_secs(2)).await;
                }
            }
        }
    });
    client
}

/// `orca/{site}/{tank}/presence`, *retained*, QoS 1.
fn presence_topic(site: &str, tank: &str) -> String {
    format!("orca/{site}/{tank}/presence")
}

fn presence_payload(online: bool) -> Vec<u8> {
    serde_json::to_vec(&serde_json::json!({ "online": online })).expect("présence sérialisable")
}

async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    #[cfg(unix)]
    let terminate = async {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut sigterm) => {
                sigterm.recv().await;
            }
            Err(_) => std::future::pending().await,
        }
    };
    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();

    tokio::select! {
        () = ctrl_c => {}
        () = terminate => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn presence_et_last_will() {
        assert_eq!(
            presence_topic("parc-nice", "a1"),
            "orca/parc-nice/a1/presence"
        );
        assert_eq!(presence_payload(true), br#"{"online":true}"#);
        assert_eq!(presence_payload(false), br#"{"online":false}"#);
    }
}
