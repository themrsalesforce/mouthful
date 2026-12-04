"""Local-only account provisioning and retention commands."""

import sqlite3

import click
from flask.cli import with_appcontext
from werkzeug.security import generate_password_hash


def purge(conn):
    cutoff = "strftime('%Y-%m-%dT%H:%M:%S','now','-30 days')"
    aged = (
        f"SELECT id FROM meals WHERE deleted_at IS NOT NULL AND deleted_at < {cutoff}"
    )
    conn.execute(f"DELETE FROM photos WHERE meal_id IN ({aged})")
    conn.execute(f"DELETE FROM conversations WHERE id IN ({aged})")
    conn.execute(f"DELETE FROM meals WHERE id IN ({aged})")
    conn.execute(f"DELETE FROM replays WHERE created_at < {cutoff}")
    conn.execute("DELETE FROM quota WHERE started<unixepoch()-60")
    conn.execute("DELETE FROM agent_links WHERE expires<=unixepoch()")
    conn.execute("DELETE FROM sessions WHERE expires <= unixepoch()")
    conn.execute("DELETE FROM login_windows WHERE started < unixepoch()-900")
    conn.execute("DELETE FROM photo_uploads WHERE day < date('now','-2 days')")


def install(app, db):
    @app.cli.command("create-owner")
    @click.option("--username", prompt=True)
    @click.password_option()
    @with_appcontext
    def create_owner(username, password):
        """Provision a private login directly on the journal host."""
        if not 2 <= len(username.strip()) <= 48 or not 8 <= len(password) <= 256:
            raise click.ClickException(
                "Use a username of 2–48 and a password of 8–256 characters."
            )
        try:
            db().execute(
                "INSERT INTO users(username,password) VALUES(?,?)",
                (username.strip(), generate_password_hash(password)),
            )
            db().execute("INSERT INTO auth_events(event,outcome,username) VALUES('create-owner','success',?)", (username.strip(),))
            db().commit()
        except sqlite3.IntegrityError:
            raise click.ClickException("Username is already in use.") from None
        click.echo("Account created.")

    @app.cli.command("purge-expired")
    @with_appcontext
    def prune():
        """Purge meals and their photos after the 30-day recovery window."""
        db().execute("BEGIN IMMEDIATE")
        purge(db())
        db().commit()
        db().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        click.echo("Retention sweep complete.")

    @app.cli.command("restore-meal")
    @click.argument("username")
    @click.argument("meal_id")
    @with_appcontext
    def restore(username, meal_id):
        """Restore one recently deleted meal for its owner.

        Meal ids from the API can start with a dash. Pass -- before the id
        so Click does not treat it as an option.
        """
        result = db().execute(
            """UPDATE meals SET deleted_at=NULL WHERE id=? AND
            owner=(SELECT id FROM users WHERE username=?) AND deleted_at IS NOT NULL
            AND deleted_at>=strftime('%Y-%m-%dT%H:%M:%S','now','-30 days')""",
            (meal_id, username),
        )
        if not result.rowcount:
            raise click.ClickException("No recoverable meal matched this owner and ID.")
        db().commit()
        click.echo("Meal restored.")
