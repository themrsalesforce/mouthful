# Food and Macro Tracker: Developer Handoff Spec

Version 1.0, November 30, 2026. Prepared for the developer who will build the real app.

**What we need back from you:** a **base URL** for the API and an **API key** (see section 9). Our assistant will use only those two things to write meals and read days. Please send the key through a secure channel, never in a chat message or email body.


---

## 1. Product vision

A personal food and macro tracker that is as easy as texting a photo.

The user takes a photo of a meal, or of a menu, and sends it in a normal chat (iMessage) to her personal assistant. The assistant estimates calories and protein, carbs and fat, asks one short question when it is unsure, and writes the meal to the tracker. She opens the app and sees her day: how much she ate, how much she has left, and her deficit, with the meal photos.

Principles:

1. **Zero typing.** Logging happens in chat. The app is for looking at the day, not for data entry (manual add and edit exist as a fallback).
2. **App-like, not web-like.** One tap from the home screen to today.
3. **Private by default.** Meal photos and health numbers are personal data. See section 10.
4. **Honest estimates.** Numbers from photos are estimates. The UI says so, and each meal carries a confidence level.
5. **Confirm before logging.** The assistant never logs something the user did not eat.

Non-goals for version 1: social features, barcode scanning, a food database search, recipe import, wearables sync (burn is a number the user sets), medical advice.

## 2. What exists today (prototype)

A single private hosted web page, built and edited by the assistant. It is the design reference, not the architecture to reuse.

- Mobile-first layout with a day header (previous and next day arrows).
- Energy summary: three rings for **Eaten**, **Deficit** and **Left to eat**, plus a row showing **Goal**, **Burn (est.)** and **Total today**.
- Macro progress bars for protein, carbs and fat against daily targets, with percent.
- Meals grouped Breakfast, Lunch, Dinner, Snacks. Each meal shows a photo thumbnail (tap to enlarge), name, time, P/C/F grams, kcal and a note.
- Day totals computed from the meals. Targets are provisional constants.
- Data lives in a source file in the page code. Adding a meal means editing the code and republishing. This is the main reason for a real backend.
- Limits found: no per-site icon or full-screen app mode from the hosting shell, no API to write data, no live updates. The home screen icon opens a generic page.


## 3. Reference app

Take the information design and the rhythm from it: targets with progress bars, an energy summary with three rings, a diary grouped by meal. **Do not copy its branding, name, colors, icons or ads.**

What she likes about it, from her own request: total calories for the day, her deficit, how much she ate, how much she has left, and the app-like look.

## 4. Users and flows

Single user in v1 (one account). Design the data model with a `user_id` so family members can be added later.

### 4.1 Main flow: log by photo (chat, not in the app)

1. User sends a meal photo (or a menu photo) to the assistant by iMessage.
2. Assistant identifies the food, estimates portion, kcal, P/C/F. For a menu, it estimates the dishes the user says she will eat or ate.
3. If unsure whether she ate it (or how much, or what is in a drink), the assistant asks one short question. Example: "Whole milk in the matcha?" or "Did you eat the bread?"
4. Only after the user confirms, the assistant calls the API to create the meal with `status: "confirmed"`. Photo is uploaded with the meal.
5. The app shows it on the day. The user can open the app any time, or ask the assistant "how am I doing today".

Rule: **confirm before logging.** The API supports a `pending` status so the assistant can stage an entry, but pending entries are excluded from totals until confirmed.

### 4.2 Manual fallback in the app

Add, edit, delete a meal; change meal type; change targets. Edits made in the app win over assistant estimates. The assistant can read the day through the API and see the edits.

### 4.3 Optional preferences (kosher and family context)

The user's household may keep kosher and may log meals for a family. These are **optional preferences stored as profile settings, never assumptions**:

- `dietary_notes`: free text such as "keeps kosher". Used only to help the assistant estimate and suggest, never to block or judge a log.
- Possible later: a "family" mode with several people sharing one household, each with their own targets. Out of scope for v1 but do not block it in the data model.

## 5. Screens and layout

Mobile first (design at 390 px wide, check at 320 and 1280). Light theme, warm neutral background, rounded cards, calm type. Native feel: large tap targets (44 px minimum), no hover-only actions.

### 5.1 Today (home screen)

Top to bottom:

1. **Day header:** previous arrow, title ("Today", "Yesterday", or "Tue, Nov 24") with the full date under it, next arrow. Next is disabled on today. A date picker opens from the title.
2. **Energy summary card:** three rings.
   - **Eaten:** value = eaten kcal, ring fill = eaten / goal.
   - **Deficit:** value = expenditure minus eaten, ring fill = deficit / expenditure.
   - **Left to eat:** value = goal minus eaten, ring fill = max(0, left) / goal. If negative, show the negative number in a warning tone and a full ring.
   - Below the rings, a row: **Goal**, **Burn (est.)**, **Total today**.
3. **Macros card:** three bars (protein, carbs, fat) showing `value / target g` and percent. The bar caps at 100 percent but the percent text can exceed it.
4. **Meal cards:** one card per meal type that has entries, in order Breakfast, Lunch, Dinner, Snacks. Card header: meal type and kcal subtotal. Each row: 56 px photo thumbnail, name, time and P/C/F, kcal on the right. Tap the thumbnail to enlarge. Tap the row to open details.
5. **Footer note:** "Estimates from photos and menus."
6. Empty day: "Nothing logged for this day."

Bottom tab bar (optional in v1): Today, History, Settings.

### 5.2 Meal detail

Full-width photo (swipe if several), name, meal type, time, kcal, P/C/F, confidence label (low, medium, high), note, source (photo, menu, text, manual), status. Actions: edit, delete, move to another meal type or day.

### 5.3 History

List of days, newest first, each row: date, eaten kcal, remaining or over, a mini macro bar. Tap to open that day. A simple weekly average view is nice to have.

### 5.4 Settings

Daily targets (goal kcal, expenditure kcal, protein, carbs, fat), timezone, units, dietary notes (optional), API keys (view status, rotate), export my data, delete my account and data.

### 5.5 Visual notes

Use ring colors teal (eaten), orange (deficit), purple (left); macro bars green (protein), teal (carbs), violet (fat); cards on a warm off-white with a hairline border and 20 px radius. You can restyle, but keep the same information hierarchy.

## 6. Calculation rules

All values are per user per local calendar day (user timezone, default America/New_York).

- `eaten_kcal` = sum of `kcal` of meals with `status = confirmed` on that day.
- `protein_g`, `carbs_g`, `fat_g` = sums of the same.
- `remaining_kcal` = `goal_kcal` minus `eaten_kcal`. May be negative.
- `deficit_kcal` = `expenditure_kcal` minus `eaten_kcal`. May be negative (a surplus).
- Macro percent = `eaten_g / target_g * 100`, rounded to a whole percent.
- Rounding: store macros to 0.1 g and kcal to 1. Display kcal as whole numbers with a thousands separator.
- Net carbs are not tracked in v1 (the reference app shows net carbs; we show carbs). Add fiber later if wanted.
- Do not derive kcal from macros on the server. The assistant supplies kcal and macros, and the server stores them. A client may show a warning if `4*P + 4*C + 9*F` differs from kcal by more than 25 percent.

Worked example (sample data, 2026-11-30): meals 280 + 500 + 170 = 950 kcal eaten. Goal 1850, so remaining 900. Expenditure 2300, so deficit 1350. Protein 44.5 g, carbs 62 g, fat 49 g against 105.5, 210.5 and 65.5 g.

Targets are provisional numbers copied from the user's other app. Target and expenditure are user-editable and stored per user, with an effective date so history keeps the targets that applied on that day.

## 7. Data model

The [sample schema](sample-schema.json) describes the original data model.

**User:** `id`, `display_name`, `timezone`, `units` (`metric` or `us`), `dietary_notes` (optional), `created_at`.

**Targets (versioned):** `user_id`, `effective_from` (date), `goal_kcal`, `expenditure_kcal`, `protein_g`, `carbs_g`, `fat_g`. The target for a day is the latest row with `effective_from <= day`.

**Meal:** `id`, `user_id`, `date` (local date), `meal_type` (`breakfast`, `lunch`, `dinner`, `snack`), `eaten_at` (optional timestamp), `name`, `kcal`, `protein_g`, `carbs_g`, `fat_g`, `estimate_confidence` (`low`, `medium`, `high`), `source` (`photo`, `menu`, `text`, `manual`), `photo_ids` (zero or more), `note`, `status` (`confirmed`, `pending`), `created_by` (`assistant`, `user`), `created_at`, `updated_at`, `deleted_at` (soft delete).

**Photo:** `id`, `user_id`, `meal_id`, `content_type`, `bytes`, `width`, `height`, `created_at`. Store originals privately in object storage and serve resized versions through signed, expiring URLs.

**API key:** `id`, `user_id`, `name`, `hash` (store only a hash), `scopes` (`meals:write`, `days:read`), `created_at`, `last_used_at`, `revoked_at`.

## 8. Proposed API (for the chat assistant)

Base URL: provided by the developer. All paths below are relative to it and versioned under `/v1`. JSON over HTTPS only. Times are ISO 8601 with offset. Dates are `YYYY-MM-DD` in the user's timezone.

### 8.1 Authentication

Every request carries `Authorization: Bearer <API_KEY>`. The key maps to exactly one user and has scopes. Requests without a valid key get `401`. A valid key without the needed scope gets `403`. Keys can be rotated and revoked from Settings. Rate limit per key (suggested 60 requests per minute); over the limit returns `429` with `Retry-After`.

For writes that could be retried, the client sends `Idempotency-Key: <uuid>`. Repeating the same key with the same body returns the original response (`200`, not a duplicate meal).

### 8.2 Endpoints

| Method | Path | Purpose | Scope |
| --- | --- | --- | --- |
| GET | `/v1/health` | Liveness and key check, returns the user's id and timezone | any |
| GET | `/v1/days/{date}` | One day: targets, totals, meals | `days:read` |
| GET | `/v1/days?from=&to=` | Range of day summaries (max 92 days) | `days:read` |
| POST | `/v1/meals` | Create a meal, with optional photo upload | `meals:write` |
| GET | `/v1/meals/{id}` | One meal | `days:read` |
| PATCH | `/v1/meals/{id}` | Edit fields, confirm a pending meal | `meals:write` |
| DELETE | `/v1/meals/{id}` | Soft delete | `meals:write` |
| POST | `/v1/meals/{id}/photos` | Add another photo to a meal | `meals:write` |
| GET | `/v1/targets` | Current targets | `days:read` |
| PUT | `/v1/targets` | Set targets from a date (body has `effective_from`) | `meals:write` |

### 8.3 Create a meal with a photo

`POST /v1/meals` as `multipart/form-data`:

- Part `meal`: `application/json`
- Part `photo`: image file (`image/jpeg`, `image/png`, `image/webp`, `image/heic`), up to 10 MB. Optional, up to 4 parts named `photo`.

`meal` JSON:

```json
{
  "date": "2026-11-30",
  "meal_type": "breakfast",
  "eaten_at": "2026-11-30T10:40:00-05:00",
  "name": "Example breakfast bowl",
  "kcal": 280,
  "protein_g": 8,
  "carbs_g": 30,
  "fat_g": 10,
  "estimate_confidence": "medium",
  "source": "photo",
  "note": "Estimated serving.",
  "status": "confirmed"
}
```

Also accept `application/json` only (no photo), and a `photo_url` field the server fetches once, for a photo already hosted. If the assistant can only send base64, accept `photos: [{"content_type": "image/jpeg", "data_base64": "..."}]`.

Response `201`:

```json
{
  "id": "meal_01",
  "date": "2026-11-30",
  "meal_type": "breakfast",
  "name": "Example breakfast bowl",
  "kcal": 280, "protein_g": 8, "carbs_g": 30, "fat_g": 10,
  "status": "confirmed",
  "photos": [{ "id": "photo_01", "thumb_url": "https://.../signed", "expires_at": "2026-11-30T11:40:00-05:00" }],
  "day": { "eaten_kcal": 280, "remaining_kcal": 1570, "deficit_kcal": 2020 },
  "created_at": "2026-11-30T10:44:02-05:00"
}
```

The response includes the updated day totals so the assistant can reply "280 logged, 1,570 left" without a second call.

### 8.4 Read a day

`GET /v1/days/2026-11-30` returns `200`:

```json
{
  "date": "2026-11-30",
  "timezone": "America/New_York",
  "targets": { "goal_kcal": 1850, "expenditure_kcal": 2300, "protein_g": 105.5, "carbs_g": 210.5, "fat_g": 65.5 },
  "totals": { "eaten_kcal": 950, "remaining_kcal": 900, "deficit_kcal": 1350, "protein_g": 44.5, "carbs_g": 62, "fat_g": 49 },
  "meals": [ { "id": "meal_01", "meal_type": "breakfast", "name": "...", "kcal": 280, "status": "confirmed", "photos": [] } ]
}
```

By default pending meals are listed but excluded from totals; add `?include_pending=false` to hide them.

### 8.5 Edit and delete

`PATCH /v1/meals/{id}` accepts any subset of the writable fields; unknown fields are rejected with `422`. Set `status` to `confirmed` to confirm. `DELETE` returns `204`. Deleted meals are excluded everywhere and can be restored by support for 30 days.

### 8.6 Errors

All errors use one shape and a stable `code`:

```json
{ "error": { "code": "validation_failed", "message": "kcal must be 0 or more", "fields": { "kcal": "min 0" }, "request_id": "req_abc123" } }
```

| HTTP | code | When |
| --- | --- | --- |
| 400 | `bad_request` | Malformed JSON or multipart |
| 401 | `unauthorized` | Missing or invalid key |
| 403 | `forbidden` | Key lacks the scope, or key is revoked |
| 404 | `not_found` | Meal or day resource does not exist for this user |
| 409 | `idempotency_conflict` | Same `Idempotency-Key` with a different body |
| 413 | `photo_too_large` | Photo above 10 MB |
| 415 | `unsupported_media_type` | Not an accepted image type |
| 422 | `validation_failed` | Field rules (negative numbers, bad enum, bad date) |
| 429 | `rate_limited` | Too many requests; honor `Retry-After` |
| 5xx | `server_error` | Retryable; client retries with the same `Idempotency-Key` |

Every response carries `X-Request-Id`.

### 8.7 How our chat uses it

1. Confirmed meal: `POST /v1/meals` (with photo, `Idempotency-Key`), reply to the user with the returned day totals.
2. "How am I doing today?": `GET /v1/days/{today}`.
3. User says "that was actually oat milk": `PATCH /v1/meals/{id}`.
4. User says "remove lunch": `DELETE /v1/meals/{id}` after confirming.
5. Weekly check: `GET /v1/days?from=&to=`.

The chat side holds the API key; the key is never shown in chat or in the app UI after creation.

## 9. What the developer returns

1. **Base URL** of the API (for example `https://api.example.com`).
2. **API key** with scopes `meals:write` and `days:read`, for the single user, delivered through a secure channel (password manager share or one-time secret link). Not in chat or email.
3. A link to the app (web or store build) and the OpenAPI file for the endpoints above, with any differences from this proposal noted.
4. A short note on how to rotate the key.

Please also deliver a test day the assistant can read, so we can verify end to end before real data goes in.

## 10. Privacy and security (requirement)

**Private by default.** This is health-adjacent personal data: meal photos, weights of food, calorie and macro numbers, targets.

- No public pages. Every app and API route requires authentication. A new account and any new data start private and stay private unless the user explicitly turns on sharing, per item, and sharing is off in v1.
- No link that shows data to anyone holding it. Photo URLs are signed and expire (suggested 60 minutes). No predictable photo URLs.
- Link previews and metadata for any shared URL must not contain meal photos, names or numbers. Page titles must not contain the user's name or health data.
- HTTPS only. Encrypt data at rest. Photos in private object storage, not a public bucket.
- API keys: shown once at creation, stored as a hash, scoped, revocable, with last-used time. Rotate on request.
- Log request ids and key ids, never photo contents or meal text in logs. No third-party analytics or ad SDKs on screens that show meals.
- Data rights: export all data (JSON plus photos) and delete the account and all data on request, including photos and backups on a stated schedule.
- Access changes (for example a sharing flag flipping) must be written to an audit log the user can see. The prototype had an unexplained sharing change on its first day; the product must make that impossible without a user action and a log entry.

## 11. Technical suggestions (not requirements)

- Mobile: a cross-platform app (React Native or Flutter) or a PWA with a proper manifest, icon, standalone display and theme color. The user wants it on her iPhone home screen with its own icon and full-screen mode.
- Backend: any stack that gives you the endpoints above and private object storage.
- Time: store UTC timestamps plus the user's timezone; derive the local date for grouping. Day boundaries are local midnight.
- Offline: cache the last viewed day for reading.
- Accessibility: all rings and bars have text values; contrast AA; dynamic type support.

## 12. Acceptance checklist

- [ ] Today screen matches section 5.1 and the numbers in the worked example (sample data gives 950 eaten, 900 left, 1,350 deficit).
- [ ] Prev/next day works; next disabled on today; empty day state.
- [ ] Meals grouped by type with photo thumbnails and enlarge on tap.
- [ ] `POST /v1/meals` with photo creates a meal, returns day totals, is idempotent.
- [ ] `GET /v1/days/{date}` returns targets, totals and meals; pending meals excluded from totals.
- [ ] All error codes in 8.6 return the shared shape.
- [ ] Unauthenticated access to any page, API route or photo URL fails; signed photo URLs expire.
- [ ] No data in page titles, previews or logs.
- [ ] Base URL and API key delivered securely; key rotation tested.
- [ ] Export and delete work.

## 13. Open questions for the user

1. Should family members get their own profiles and targets (household mode)?
2. Does she want a weekly summary (average calories, deficit, macro trends)?
3. Are her calorie targets and burn number final, or should the app compute them from height, weight and goals?
4. Does she want weight tracking next to calories?
5. Which phone (iPhone assumed) and does she want an App Store build or is a home screen web app enough?
