FROM rust:1.90-slim-bookworm AS build

WORKDIR /src

# Dépendances compilées dans une couche à part, réutilisée tant que Cargo.lock ne change pas.
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && echo "fn main() {}" > src/main.rs \
    && cargo build --release --locked \
    && rm -rf src target/release/deps/orca_edge* target/release/orca-edge

COPY src ./src
RUN cargo build --release --locked

FROM debian:bookworm-slim

RUN useradd --system --uid 1000 orca \
    && mkdir -p /var/lib/orca-edge && chown orca /var/lib/orca-edge
COPY --from=build /src/target/release/orca-edge /usr/local/bin/orca-edge
USER orca

# Base SQLite locale (numéro des rapports, puis tampon) : à monter en volume pour survivre au
# redémarrage du conteneur.
ENV ORCA_EDGE_DATA_DIR=/var/lib/orca-edge
VOLUME /var/lib/orca-edge

ENTRYPOINT ["orca-edge"]
