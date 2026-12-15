//! Contrôleur de bassin ORCA (edge).
//!
//! Interroge chaque capteur en Modbus TCP à sa période propre (temps simulé), prétraite et
//! qualifie les mesures (P3 à P7), et publie la température en MQTT (provisoire, contrôleur v0).

mod acl;
mod clock;
mod config;
mod filter;
mod fusion;
mod measurement;
mod modbus;
mod pipeline;
mod quality;
mod schedule;

use std::process::ExitCode;
use std::time::{Duration, Instant};

use rumqttc::{AsyncClient, Event, MqttOptions, Packet, QoS};
use tokio::sync::watch;
use tokio::time::{MissedTickBehavior, interval, sleep};
use tracing_subscriber::EnvFilter;

use crate::acl::SENSORS;
use crate::clock::{CLOCK_TOPIC, ClockRef, SimClock, wall_now};
use crate::config::Config;
use crate::measurement::Measurement;
use crate::modbus::ModbusClient;
use crate::pipeline::{Pipeline, Reading, Sample};
use crate::quality::Quality;
use crate::schedule::Schedule;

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

    run(config).await;
    ExitCode::SUCCESS
}

/// État de l'acquisition d'un bassin.
struct Controller {
    config: Config,
    modbus: ModbusClient,
    mqtt: AsyncClient,
    clock: SimClock,
    schedule: Schedule,
    pipeline: Pipeline,
}

async fn run(config: Config) {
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
    if let Err(e) = controller.mqtt.disconnect().await {
        tracing::debug!(error = %e, "déconnexion MQTT");
    }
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
        }
        for event in events {
            tracing::warn!(?event, "événement");
        }
        if let Some(t) = samples.iter().find(|s| s.quantity == "temperature_c") {
            self.publish_temperature(t);
        }
    }

    /// Publication provisoire de S01 sur `measurement/temperature` (contrôleur v0).
    fn publish_temperature(&self, sample: &Sample) {
        let Some(s01) = sample.sensors.iter().find(|p| p.sensor == "S01") else {
            return;
        };
        let measurement = Measurement {
            sensor: s01.sensor,
            value: s01.value,
            unit: sample.unit,
            timestamp: sample.timestamp.to_datetime(),
        };
        let topic = measurement::topic(&self.config.site, &self.config.tank);
        let payload = serde_json::to_vec(&measurement).expect("mesure sérialisable");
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

    let (client, mut eventloop) = AsyncClient::new(options, 64);
    let subscriber = client.clone();
    let broker = format!("{}:{}", config.mqtt_host, config.mqtt_port);
    tokio::spawn(async move {
        loop {
            match eventloop.poll().await {
                Ok(Event::Incoming(Packet::ConnAck(_))) => {
                    tracing::info!(%broker, "connecté au broker MQTT");
                    if let Err(e) = subscriber.try_subscribe(CLOCK_TOPIC, QoS::AtLeastOnce) {
                        tracing::warn!(error = %e, "abonnement à l'horloge impossible");
                    }
                }
                Ok(Event::Incoming(Packet::Publish(p))) if p.topic == CLOCK_TOPIC => {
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
