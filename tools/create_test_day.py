"""Create a disposable assistant acceptance account on a fresh, isolated volume."""
import argparse
import base64
import getpass
import os
import sys
import uuid
from pathlib import Path

TEST_DATE = "2026-11-24"
USERNAME = "journal-test"
ROOT = Path(__file__).resolve().parents[1]


def expect(response, status):
    if response.status_code != status:
        data = response.get_json(silent=True) or {}
        raise RuntimeError(f"Expected HTTP {status}, received {response.status_code}. {data.get('error', '')}")
    return response.get_json(silent=True)


def create_fixture(directory, password):
    # Refuse existing paths, including the real journal volume.
    directory.mkdir(mode=0o700, exist_ok=False)
    os.environ.update(DATA_DIR=str(directory), REGISTRATION_OPEN="0", COOKIE_SECURE="0")
    sys.path.insert(0, str(ROOT))
    from app import app

    web = app.test_client()
    bot = app.test_client()
    account = app.test_cli_runner().invoke(args=["create-owner", "--username", USERNAME],
                                           input=f"{password}\n{password}\n")
    if account.exit_code:
        raise RuntimeError("Failed to provision the isolated test account.")
    expect(web.post("/api/login", json={"username": USERNAME, "password": password}), 200)
    token = expect(web.post("/api/key"), 200)["key"]
    auth = {"Authorization": "Bearer " + token}
    targets = {"effective_from": TEST_DATE, "goal_kcal": 2000, "expenditure_kcal": 2400,
               "protein_g": 100, "carbs_g": 250, "fat_g": 70}
    expect(bot.put("/v1/targets", json=targets, headers=auth), 200)
    # The photo exercises private storage and signed links using a journal icon.
    fixture = base64.b64encode((ROOT / "static" / "icon.png").read_bytes()).decode("ascii")
    meals = [
        ("Breakfast fixture", "breakfast", 425, 18, 60, 12, "confirmed"),
        ("Lunch fixture", "lunch", 575, 32, 65, 21, "confirmed"),
        ("Unconfirmed drink", "snack", 110, 2, 20, 4, "pending"),
    ]
    for index, (name, category, kcal, protein, carbs, fat, status) in enumerate(meals):
        meal = dict(name=name, date=TEST_DATE, meal_type=category, kcal=kcal, protein_g=protein,
                    carbs_g=carbs, fat_g=fat, status=status, estimate_confidence="medium",
                    source="manual", note="Synthetic integration fixture.")
        if index == 1:
            meal["photos"] = [{"content_type": "image/png", "data_base64": fixture}]
        headers = {**auth, "Idempotency-Key": str(uuid.uuid4())}
        created = expect(bot.post("/v1/meals", json=meal, headers=headers), 201)
        replayed = expect(bot.post("/v1/meals", json=meal, headers=headers), 200)
        if replayed["id"] != created["id"]:
            raise RuntimeError("Retry created a second meal.")
    day = expect(bot.get("/v1/days/" + TEST_DATE, headers=auth), 200)
    expected = dict(eaten_kcal=1000, remaining_kcal=1000, deficit_kcal=1400,
                    protein_g=50, carbs_g=125, fat_g=33)
    if len(day["meals"]) != 3 or any(day["totals"].get(k) != v for k, v in expected.items()):
        raise RuntimeError("The test day did not match the expected rows and totals.")
    # Issuing a key in Settings will provision the real test connector credential.
    response = web.delete("/api/key")
    if response.status_code not in (200, 204):
        raise RuntimeError("Test key revocation failed.")
    if bot.get("/v1/health", headers=auth).status_code not in (401, 403):
        raise RuntimeError("Revoked key still works.")
    expect(web.post("/api/logout"), 200)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="A new directory inside an existing private folder.")
    directory = parser.parse_args().directory.expanduser().resolve()
    if directory.exists() or not directory.parent.is_dir():
        parser.error("Choose a new directory inside an existing private folder.")
    password = getpass.getpass(f"Choose a password for {USERNAME}: ")
    if not 8 <= len(password) <= 256 or getpass.getpass("Repeat password: ") != password:
        parser.error("Passwords must match and contain 8–256 characters.")
    create_fixture(directory, password)
    print(f"Verified {TEST_DATE}. Sign in as {USERNAME} after starting the app with DATA_DIR={directory}.")


if __name__ == "__main__":
    main()
