FROM rust:1.85-bookworm AS verify
WORKDIR /src
COPY verify-gate /src/verify-gate
RUN cargo build --manifest-path /src/verify-gate/Cargo.toml --release --locked

FROM python:3.11-slim
WORKDIR /srv/app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ .
COPY --from=verify /src/verify-gate/target/release/blocksim-verify /usr/local/bin/blocksim-verify
ENV BLOCKSIM_VERIFY_BIN=/usr/local/bin/blocksim-verify
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
