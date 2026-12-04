# Deploying Mouthful

Mouthful is a Flask app served by gunicorn. The container runs as the unprivileged user `morselogue` and stores the SQLite journal on a volume mounted at `/var/lib/morselogue`. That user and path keep an older project name so an existing volume can be mounted without a rename. A new install can use the same names.

## Configure

Copy `.env.example` to `.env` and set the values for this host. Do not commit `.env`.

| Variable | Purpose |
| --- | --- |
| `XAI_API_KEY` | Grok key for in-app meal photo estimates. Preferred when set. |
| `XAI_MODEL` | Vision model id. Default `grok-4.7`. |
| `XAI_REASONING_EFFORT` | `low` (default), `medium`, `high`, or `xhigh`. |
| `MEAL_AI_PROVIDER` | `xai` or `openai`. Leave empty to choose from whichever key is set. |
| `OPENAI_API_KEY` | Optional. Used when it is the only key, or when the provider is `openai`. |
| `OPENAI_MODEL` | Default `gpt-6.2-astra`. |
| `PUBLIC_BASE_URL` | Public HTTPS origin, with no path. Photo links and link-preview tags use it. |
| `PUBLIC_ORIGIN` | Optional override for those same public links. |
| `COOKIE_SECURE` | `1` on HTTPS. `0` only for a local HTTP process. |
| `REGISTRATION_OPEN` | `1` lets visitors create accounts. `0` is operator-only. |
| `PHOTO_HOSTS` | Comma-separated HTTPS hostnames the server may fetch remote meal images from. Leave empty unless you need one. |
| `HOST_PORT` | Loopback port published by Compose. Default `8793`. |
| `TRUSTED_PROXY_IP` | Set only to a reverse proxy that appends the client address to `X-Forwarded-For`. |

Put provider keys in the secret store your host already uses. The image does not contain them.

## Run

```sh
docker compose up -d --build
```

Compose publishes `127.0.0.1:${HOST_PORT:-8793}` only. Put TLS on a reverse proxy in front of that port. Preserve the `Host` header, redirect HTTP to HTTPS, and allow request bodies of about 60 MiB so four photos can be uploaded. Keep application logs free of bodies, query strings, cookies, and `Authorization` headers.

On the HTTPS site, set `COOKIE_SECURE=1`. Create the first operator account with registration open, or set `REGISTRATION_OPEN=0` and run:

```sh
docker compose exec web flask --app app create-owner
```

The journal volume and its backups belong on encrypted storage. The host is responsible for disk encryption, backup retention, and TLS.

## Daily maintenance

Schedule this once a day. It removes soft-deleted meals and photos past the 30-day recovery window, expired idempotency records, and stale sessions.

```sh
docker compose exec -T web flask --app app purge-expired
```

Take an encrypted backup of the SQLite file on the same schedule. Keep those copies for at most 30 days, including replicas, and restore one onto a separate volume before you depend on the backup. After a restore, reconcile account deletions and key revocations that happened after the snapshot.

To restore one meal inside the recovery window:

```sh
docker compose exec web flask --app app restore-meal USERNAME -- MEAL_ID
```

## Reverse proxy and administration

`TRUSTED_PROXY_IP` must be the proxy address the app actually sees. Do not trust `X-Forwarded-For` from the public internet. A file named `trusted-proxy` next to the application is also read; do not commit that file.

Gunicorn may log `Permission denied: '/home/morselogue'` at startup because the image creates that user without a home directory. Requests are unaffected.

Accounts with the administrator flag can open `/admin` after signing in. Elevated sessions last one hour. Nothing in the app hardcodes an administrator username.

## Updating a running container

A normal release is a new image and a new container with the same volume. Replacing the container clears `/dev/shm`, which drops unclaimed setup envelopes. Ask people to request a fresh link, or copy those envelopes aside before the swap.

`tools/hot_deploy.sh` copies named files into a container you choose and signals gunicorn with `HUP`, which keeps those envelopes. It does not know a host until you set `DEPLOY_HOST`. See the script header for `DEPLOY_USER`, `DEPLOY_CONTAINER`, `DEPLOY_SSH`, and `DEPLOY_BACKUP_CMD`.

Build the next image from the same commit you copied in, so a later recreate does not roll the files back.
