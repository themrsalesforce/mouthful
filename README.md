# Mouthful

![Mouthful: snap your meal, know your macros](static/og-card.png)

Mouthful is a meal-photo journal. You snap a meal, a vision model estimates the calories and the protein, carbs, and fat, and you review the numbers before they are saved. Today shows what you ate, what is left against your target, and the deficit against your estimated burn. History revisits a day. Settings holds targets, data export, and access for an assistant that can log meals through the API.

The author's running copy is [eat.mrsalesforce.com](https://eat.mrsalesforce.com). A checkout of this repository does not point at that server unless you set it.

Photo estimates use [Grok](https://docs.x.ai/developers/grok-4-7) by default. OpenAI remains available. Manual entry works with no model key at all.

## Features

- Camera or library photo, then a review sheet. Nothing is logged until you save.
- Grok vision estimates, with OpenAI as an optional provider. The model id is configurable.
- Daily calorie target, estimated burn, and protein, carb, and fat targets, with a history of when each target started.
- Day view, history, and a ZIP export of the journal and its photos.
- Installable from the browser (home screen web app).
- API keys and a browser-based agent connection for an assistant that reads days and writes meals.
- Optional administrator tools for a small team: suspend, delete, password reset, and an authentication log.

The day-to-day guide is [GETTING_STARTED.md](GETTING_STARTED.md). Connector setup is [INTEGRATION.md](INTEGRATION.md). Hosting is [docs/DEPLOY.md](docs/DEPLOY.md).

## Quick start

Use Python 3.12 or 3.13 on a host with the IANA time zone database.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
COOKIE_SECURE=0 .venv/bin/gunicorn --bind 127.0.0.1:8793 --workers 1 --threads 4 --timeout 150 app:app
```

Open [http://127.0.0.1:8793](http://127.0.0.1:8793) and create an account. In Settings, enter targets and the date they start. On an iPhone, open the HTTPS site in Safari and use Add to Home Screen.

Without `XAI_API_KEY` or `OPENAI_API_KEY`, photo estimates stay off and you can still type the meal in. The legacy conversation view at `/static/conversations.html` uses the same server-side model.

## How Grok is used

In-app estimates call the xAI [Responses API](https://docs.x.ai/developers/model-capabilities/images/understanding) at `https://api.x.ai/v1/responses`. The default model is `grok-4.7`, which accepts text and image input and returns text. Photos go up as `input_image` parts (JPEG, PNG, or WebP data URLs) with `detail` set to `high`. The reply is strict JSON: a short message and, when the model is ready, a meal title, category, calories, and macros.

`store` is sent as `false`. xAI otherwise keeps Responses API traffic for 30 days, and a meal photo should not sit there. Grok 4.7 reasons at `high` effort unless told otherwise, which can outlast the app's request timeout, so the default `XAI_REASONING_EFFORT` is `low`. Raise it, and the gunicorn and proxy timeouts, if you want more thinking on a nutrition label.

Provider choice:

| What is set | What runs |
| --- | --- |
| `XAI_API_KEY` only, or both keys and no provider | Grok |
| `OPENAI_API_KEY` only | OpenAI, same request shape as before, model `gpt-6.2-astra` unless `OPENAI_MODEL` is set |
| `MEAL_AI_PROVIDER=openai` or `xai` | That provider, which must have its own key |
| Neither key | No estimate. Saving a meal by hand still works |

An existing server that only has `OPENAI_API_KEY` in its environment keeps calling OpenAI. Adding Grok does not switch that server until `XAI_API_KEY` is set or `MEAL_AI_PROVIDER=xai`.

The journal API the assistant calls (`/v1/meals`, `/v1/days`, and the rest) is separate. It uses a Mouthful API key from Settings, not the Grok key. See [INTEGRATION.md](INTEGRATION.md).

## Environment

Copy `.env.example` to `.env`. The variables that matter for a first run:

| Variable | Purpose |
| --- | --- |
| `XAI_API_KEY` | xAI key from [the xAI console](https://console.x.ai/). |
| `XAI_MODEL` | Default `grok-4.7`. Any current vision model id from the xAI docs. |
| `XAI_REASONING_EFFORT` | `low` by default. |
| `MEAL_AI_PROVIDER` | `xai` or `openai`. Empty follows the table above. |
| `OPENAI_API_KEY` | Optional OpenAI key. |
| `OPENAI_MODEL` | Default `gpt-6.2-astra`. |
| `PUBLIC_BASE_URL` | Public HTTPS origin of this install, such as `https://meals.example.com`. |
| `COOKIE_SECURE` | `1` behind HTTPS. `0` for the local command above. |
| `REGISTRATION_OPEN` | `1` allows new accounts. |
| `PHOTO_HOSTS` | Extra HTTPS hosts the server may fetch meal images from. Usually empty. |

`XAI_BASE_URL` and `OPENAI_BASE_URL` override the API roots. Leave them unset for `https://api.x.ai/v1` and `https://api.openai.com/v1`.

## Deploy

```sh
docker compose up -d --build
```

Put a TLS reverse proxy in front of the loopback port, keep the journal volume on encrypted storage, and schedule `flask --app app purge-expired` daily. Details, backup expectations, and a restart-free copy script are in [docs/DEPLOY.md](docs/DEPLOY.md).

## Verify

```sh
.venv/bin/python -m unittest discover -s tests -v
```

CI runs that suite on Python 3.12 and checks `static/*.js` with `node --check`. [tools/create_test_day.py](tools/create_test_day.py) builds an isolated account with fictional foods.

## Contributing

Issues and pull requests are welcome.

- Run the unit tests before sending a change. The meal-model tests mock the HTTP call; do not add a test that sends a real photo to a provider.
- Do not commit `.env`, API keys, journal databases, backups, or meal photos. `.gitignore` covers the usual local files. Sample images in the repo are the logo and the link-preview card.
- Keep provider keys and journal API keys in the host's secret store. The app never writes them into the database as the raw value.
- User-facing copy should not assume who operates a particular install.

The [developer specification](docs/developer-spec.md) is the original product brief.

## License

[MIT](LICENSE). Copyright 2026 Shmuel Chaikin / Mr Salesforce.
