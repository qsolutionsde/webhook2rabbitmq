# webhook2rabbitmq

A FastAPI service that exposes configurable webhook endpoints, wraps whatever
they receive as a [CloudEvent](https://cloudevents.io/), and publishes it to
a RabbitMQ topic exchange. If RabbitMQ is unreachable, events are spooled to
disk (with their original receipt time preserved) and replayed automatically
once RabbitMQ comes back.

## How it works

- Each route in `config.yaml` becomes a `POST` endpoint. A route defines its
  CloudEvents `type`, an optional `source`/`subject` override, a RabbitMQ
  routing key, per-route metadata, and an optional shared-secret header check.
- `app.*` settings define app-wide metadata (CloudEvents `source` default,
  environment, instance id, extra extension attributes) stamped on every
  event regardless of route — useful for general routing/filtering by
  consumers.
- On each request, the payload is wrapped as a CloudEvent (`id` = uuid4,
  `time` = receipt time UTC) and published in structured mode
  (`application/cloudevents+json`) to the configured RabbitMQ exchange under
  the route's routing key.
- If publish fails (RabbitMQ down or connection drops), the exact same
  serialized event is written to the spool directory (`storage.data_dir`)
  instead — so `time` reflects when the webhook was *received*, not when it
  was eventually delivered.
- A background worker polls every `storage.flush_interval_seconds`: if not
  connected, it tries to reconnect; if connected, it replays spooled events
  in receipt order, stopping at the first failure so ordering is preserved.

## Configuration

Settings are layered, highest priority first:

1. Environment variables
2. A YAML config file (`config.yaml` by default; copy `config.example.yaml`
   to get started)
3. Field defaults

Environment variables use the `WEBHOOK2RABBITMQ_` prefix with `__` as the
nested delimiter, e.g.:

| Env var | Overrides |
|---|---|
| `WEBHOOK2RABBITMQ_CONFIG_FILE` | Path to the YAML config file (default `./config.yaml`) |
| `WEBHOOK2RABBITMQ_RABBITMQ__URL` | `rabbitmq.url` (AMQP connection string) |
| `WEBHOOK2RABBITMQ_RABBITMQ__EXCHANGE` | `rabbitmq.exchange` |
| `WEBHOOK2RABBITMQ_STORAGE__DATA_DIR` | `storage.data_dir` (spool folder) |
| `WEBHOOK2RABBITMQ_STORAGE__FLUSH_INTERVAL_SECONDS` | `storage.flush_interval_seconds` |
| `WEBHOOK2RABBITMQ_APP__SOURCE` | `app.source` |
| `WEBHOOK2RABBITMQ_APP__ENVIRONMENT` | `app.environment` |
| `WEBHOOK2RABBITMQ_APP__EXTRA` | `app.extra`, as a JSON object |
| `WEBHOOK2RABBITMQ_SERVER__HOST` / `WEBHOOK2RABBITMQ_SERVER__PORT` | uvicorn bind address (used by `python -m webhook2rabbitmq`) |
| `WEBHOOK2RABBITMQ_ROUTES` | The entire `routes` list, as a JSON array — an alternative to mounting a YAML file for env-only deployments |

Every field in `webhook2rabbitmq/schemas.py` is reachable this way. Routes are naturally
a YAML concern (a list of structured objects, usually including secrets), but
`WEBHOOK2RABBITMQ_ROUTES` lets you skip the YAML file entirely if you'd
rather configure routes purely through the environment.

See `config.example.yaml` for the full shape, including per-route metadata
and secret-header verification.

### CloudEvents extension attributes

`app.extra` and each route's `metadata` become CloudEvents extension
attributes. Per spec, extension names may only contain lowercase letters and
digits — keys are lowercased and stripped of any other characters (e.g.
`api_version` becomes `apiversion`), so keep names simple to avoid collisions.

## Running locally

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync --group dev          # install deps (incl. ruff, ty, pytest)
cp config.example.yaml config.yaml   # then edit routes/secrets as needed
docker compose up -d rabbitmq        # local RabbitMQ with management UI on :15672
uv run python -m webhook2rabbitmq    # or: uv run uvicorn webhook2rabbitmq.main:app --reload
```

`GET /healthz` reports RabbitMQ connectivity and how many events are
currently spooled on disk.

### Lint, type-check, test

```bash
uv run ruff check .
uv run ty check
uv run pytest
```

## Docker

```bash
docker build -t webhook2rabbitmq .
docker run -d \
  -p 8000:8000 \
  -v webhook2rabbitmq-data:/data \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -e WEBHOOK2RABBITMQ_RABBITMQ__URL=amqp://guest:guest@rabbitmq:5672/ \
  ghcr.io/<owner>/webhook2rabbitmq:latest
```

- **`/data`** is the spool directory (`WEBHOOK2RABBITMQ_STORAGE__DATA_DIR`,
  baked into the image). Mount a named volume here — anything queued while
  RabbitMQ is down is lost if the container is recreated without it.
- **`/app/config.yaml`** (`WEBHOOK2RABBITMQ_CONFIG_FILE`) is where routes are
  read from; it isn't baked into the image (it may hold webhook secrets), so
  either bind-mount your own file there or configure routes purely via
  `WEBHOOK2RABBITMQ_ROUTES` and skip the mount.

A ready-to-use RabbitMQ container for local development is in
`docker-compose.yml`.

## CI: image publishing

`.github/workflows/docker-publish.yml` builds and pushes the image to
`ghcr.io/<owner>/<repo>` whenever a `X.Y.Z` tag is pushed, after checking
that the tagged commit is reachable from `main`. It publishes `latest` plus
`X.Y.Z`/`X.Y`/`X` tags.
