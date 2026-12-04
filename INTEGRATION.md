# Mouthful integration handoff

The journal and the assistant API share one origin. Give the assistant operator the HTTPS origin, this [OpenAPI contract](openapi.json), and a key for the intended account. Set the server in the assistant's tool configuration to that origin. An authenticated browser can also download the deployed contract from `/openapi.json`, which advertises the origin configured with `PUBLIC_ORIGIN` or `PUBLIC_BASE_URL`. The contract already includes `/v1` in each path.

## Connect a browser-based AI agent

Open `/agent` in a private browser profile dedicated to the user and request a connection. Send the approval URL to the owner in their private chat. Only the owner signs in and approves. Reopen `/agent` in the same persistent browser profile to read a day or add a confirmed meal, optionally with a photo. The server identifies this browser with a Secure, HttpOnly cookie. No vault entry or API key is needed. Approval links last ten minutes. Approved grants expire after 90 days and can be disconnected individually in Settings. A browser that loses its cookie must reconnect.

## Connect an API-only assistant

1. Sign in to the intended journal, open Settings, and generate a key with `days:read` and `meals:write`. Save the one-time value directly into the connector's secret store or use a password-manager share addressed to the operator.
2. Configure the connector to send `Authorization: Bearer <key>` on journal requests. Call `GET /v1/health` and verify the returned user ID and timezone. Calculate “today” in that timezone.
3. Apply the conversation rules below. Run the synthetic acceptance day with its own credentials before connecting a personal account.

| Intent | Call | How the assistant should use it |
| --- | --- | --- |
| Log a meal | `POST /v1/meals` | Confirm what was eaten and the portion. Set `status` explicitly. Use returned `day` totals for the reply. |
| Stage an uncertain meal | `POST /v1/meals` with `status: "pending"` | Ask one short question. Retain the returned meal ID. |
| Confirm or correct | `PATCH /v1/meals/{id}` | Read the current meal first, then send only the confirmed changes. Set `status: "confirmed"` when confirmed. |
| Review a day | `GET /v1/days/{date}` | Use server totals. Add `?include_pending=false` to omit pending entries from the list. |
| Review a week | `GET /v1/days?from=YYYY-MM-DD&to=YYYY-MM-DD` | The date range is inclusive. |
| Remove a meal | `DELETE /v1/meals/{id}` | Confirm which entry to remove first. |
| Change daily targets | `PUT /v1/targets` | Use the user's chosen numbers and effective date. Earlier days retain their applicable targets. |

Send a UUID in `Idempotency-Key` for writes. Keep that UUID with the original request for retries, including an upload whose response was lost. Replay protection lasts 30 days. A repeated delete returns 204. Refresh a meal if the photo links in a replay have expired. A changed request needs a new UUID. On `429`, wait the seconds in `Retry-After`. A `409 conflict` after an in-app edit means the user should make further meal changes in the app. A `409 idempotency_conflict` means the retry payload differs from the original. On a server error, retry the same operation with bounded backoff. Record the returned `X-Request-Id` when requesting support.

The assistant supplies kcal and grams of protein, carbohydrate and fat. A new account can have no targets, in which case target-dependent totals are null. Send a multipart `meal` JSON part plus repeated `photo` file parts, or use JSON with `photos: [{"content_type": "image/jpeg", "data_base64": "..."}]`. The byte limit is 10 MiB per image, up to four images per meal. For a hosted image, `photo_url` requires a deployment-approved HTTPS host. Upload bytes when the chat platform supplies a private or temporary attachment. Retrieve private images using the journal credentials and the signed URL returned by the API. Refresh the meal to obtain fresh links after expiration.

The chat host should resolve relative image URLs against the configured journal origin and attach its credential only to that origin.

## Reproducible test day

From the repository root, run the following with the project's Python environment. The fixture tool prompts for a new test password, refuses an existing data directory, and creates one account named `journal-test`. It makes its writes through the app and revokes its verification key. Choose a fresh staging volume for each run.

```sh
test_volume="$(mktemp -d)/journal"
.venv/bin/python tools/create_test_day.py "$test_volume"
DATA_DIR="$test_volume" REGISTRATION_OPEN=0 COOKIE_SECURE=0 \
  .venv/bin/gunicorn --bind 127.0.0.1:8794 --workers 1 --threads 4 app:app
```

Open [the local test journal](http://127.0.0.1:8794), sign in with the test account, and select November 24, 2026. The lunch image is the journal icon. The sample deliberately uses fictional foods and targets. A hosted assistant needs an HTTPS staging origin pointed at this isolated journal and a new test key generated in its Settings.

| Check on 2026-11-24 | Expected result |
| --- | --- |
| Read the day | Three meals including one pending drink |
| Read with `include_pending=false` | Breakfast and lunch |
| Eaten / left / deficit | 1,000 / 1,000 / 1,400 kcal |
| Protein / carbs / fat | 50 / 125 / 33 g |
| Read the day after the user confirms the test drink | 1,110 eaten, 890 left, 1,290 deficit |
| Unauthenticated read | 401 for the day API |

For end-to-end acceptance, use the assistant itself to read this day, confirm the pending drink, and read its updated totals. In the test journal, edit the drink, reopen the same meal through the assistant, then delete the test entry after confirmation. Rotate the test key and confirm the old key fails and the new one reads the same account. These steps exercise the deployed host, credentials and actual connector.

## Prepare the production origin

- Choose the hostname and a server that can run this Flask container with persistent storage. Provision a private encrypted volume for the SQLite journal, journal sidecar files and photos. Restrict filesystem and backup access to the service and authorized administrators. Local development files use the host filesystem's encryption settings.
- Build from the repository using the Compose instructions. Terminate HTTPS at the reverse proxy, redirect HTTP, preserve the original Host, and keep the application port on loopback or a private container network. Retain `COOKIE_SECURE=1` on the HTTPS deployment. A 60 MiB proxy body limit accommodates four 10 MiB photos with base64 overhead. Limit upload sizes at both layers.
- Users can create their own account from the sign-in page. For operator-only provisioning, set `REGISTRATION_OPEN=0` and create the account with `docker compose exec web flask --app app create-owner`. Enter the username and password at the prompts. For the optional in-app estimation workflow, store a Grok key (`XAI_API_KEY`) or an OpenAI key only in the server's secret configuration. Grok is used when its key is set, unless `MEAL_AI_PROVIDER=openai`. The chat-to-journal API needs only the journal key.
- Configure the proxy and host logs to omit request and response bodies, query strings, authorization headers and cookies. Use request IDs for troubleshooting. Keep `PHOTO_HOSTS` empty unless a known image source is required.
- Configure encrypted backups to expire within 30 days on the hosting platform, including every replica. Verify a restore on a separate encrypted volume. Before reopening a restored journal, reconcile account deletions and key revocations that happened after the snapshot.
- Run the synthetic acceptance on staging. On the production hostname, check the sign-in flow, unauthenticated API rejection, authenticated health, cookie security, key rotation, and a private photo. Give the recipient the final app URL and API origin. Deliver the production key separately.

## Data retention and recovery

Schedule `docker compose exec -T web flask --app app purge-expired` daily on the journal host. The sweep purges soft-deleted meals and photos past their 30-day recovery window, expired idempotency records and stale sessions. For an owner-requested recovery inside 30 days, run `docker compose exec web flask --app app restore-meal USERNAME -- MEAL_ID`. The `--` matters because a meal id can start with a dash. Verify the restored item in the correct account and day. Account deletion removes the account and its application data immediately; the separate backup expiry above controls when retained backup copies disappear.

## Rotation and differences from the proposal

Generating a replacement key in Settings invalidates the previous value. Copy the replacement into the connector's secret store, call `GET /v1/health`, then verify the old credential is rejected. Use revoke to disconnect the assistant entirely.

Private photos live in the journal database on the protected volume. Signed, expiring links additionally require journal authentication. Images are normalized to JPEG, with a maximum long edge of 3,200 px and a 240 px thumbnail. The signed links last one hour. Relative links resolve against the configured journal origin. Set `PUBLIC_BASE_URL` to the HTTPS origin for absolute links. Remote image retrieval accepts exact hostnames listed in `PHOTO_HOSTS` on public HTTPS port 443 and rejects redirects. A fresh account starts with unset goals, and each person chooses their targets in Settings. The UI and assistant operate against the same records.

## Read the whole journal

Use the same Bearer key with `GET /v1/days/today` for meals and totals in the account timezone. `GET /v1/history` lists every logged date newest first, with daily totals and targets. Fetch `GET /v1/days/{date}` for each day's entries and photo links. `GET /v1/days?from=YYYY-MM-DD&to=YYYY-MM-DD` also includes empty dates, up to 92 days per request. `GET /v1/export` downloads an account-scoped ZIP of journal JSON and photos, including versioned targets, retained conversations and access activity. All these endpoints require the days:read scope.
