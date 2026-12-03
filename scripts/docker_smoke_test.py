"""Verify a running AranyaSetu Docker Compose stack from inside its containers.

Run from the repository folder on the host:

    docker compose exec api python -m scripts.docker_smoke_test
    docker compose exec worker python -m scripts.docker_smoke_test --role worker

Optional checks:

    --ocr             run PaddleOCR on a generated image (downloads models on first use)
    --write-marker    record a persistence marker in the database and private storage
    --check-marker    confirm the marker survived `docker compose down` / `up`

The script never prints secrets. It exits with status 1 when a required check fails.
Warnings describe optional components (for example, land-cover weights not yet installed).
"""

import argparse
import re
import secrets
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

from app.config import get_settings

MARKER_FILE = ".docker-persistence-marker"
SHARED_FILE = ".docker-shared-volume-check"
MARKER_PREFIX = "aranyasetu-persistence:"
# Standard EICAR anti-malware test string; harmless, recognised by every scanner.
EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


class Report:
    def __init__(self):
        self.failures = 0
        self.warnings = 0

    def ok(self, name, detail=""):
        print(f"[ OK ] {name}" + (f" - {detail}" if detail else ""))

    def warn(self, name, detail):
        self.warnings += 1
        print(f"[WARN] {name} - {detail}")

    def fail(self, name, detail):
        self.failures += 1
        print(f"[FAIL] {name} - {detail}")

    def run(self, name, check):
        try:
            detail = check()
        except Exception as error:  # report every failure, keep checking the rest
            self.fail(name, f"{type(error).__name__}: {error}")
        else:
            self.ok(name, detail or "")


def check_database(report, engine):
    def connect():
        with engine.connect() as connection:
            if engine.dialect.name == "postgresql":
                return connection.execute(text("SELECT version()")).scalar().split(",")[0]
            connection.execute(text("SELECT 1"))
            return engine.dialect.name

    report.run("Database connection", connect)
    if engine.dialect.name != "postgresql":
        report.warn("PostGIS", f"database dialect is {engine.dialect.name}; Docker should use PostgreSQL/PostGIS")
        return

    def postgis():
        with engine.connect() as connection:
            version = connection.execute(text("SELECT postgis_lib_version()")).scalar()
            # 0.001 degree square near Chennai: geography area must be roughly 12,300 m².
            area = connection.execute(text(
                "SELECT ST_Area(ST_GeogFromText("
                "'POLYGON((80.27 13.08,80.271 13.08,80.271 13.081,80.27 13.081,80.27 13.08))'))"
            )).scalar()
        if not 11_000 < area < 13_500:
            raise RuntimeError(f"unexpected geodesic area {area:.0f} m²")
        return f"PostGIS {version}, geodesic area check {area:.0f} m²"

    report.run("PostGIS spatial functions", postgis)


def check_migrations(report, engine):
    def head():
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        expected = set(ScriptDirectory.from_config(Config("alembic.ini")).get_heads())
        with engine.connect() as connection:
            current = {row[0] for row in connection.execute(text("SELECT version_num FROM alembic_version"))}
        if current != expected:
            raise RuntimeError(f"database at {sorted(current)}, code expects {sorted(expected)}")
        return f"schema at {', '.join(sorted(current))}"

    report.run("Database migrations", head)


def check_redis(report, settings):
    if not settings.redis_url:
        report.warn("Redis", "REDIS_URL is empty; shared rate limiting is disabled")
        return

    def ping():
        from redis import Redis

        client = Redis.from_url(settings.redis_url, socket_connect_timeout=3, socket_timeout=3)
        try:
            client.ping()
        finally:
            client.close()
        return "ping answered"

    report.run("Redis", ping)


def check_malware_scanner(report, settings):
    from app.services.malware import ClamAVScanner, MalwareDetectedError

    if not settings.clamav_host:
        report.warn("ClamAV", "CLAMAV_HOST is empty; uploads are not malware-scanned")
        return
    scanner = ClamAVScanner(settings.clamav_host, settings.clamav_port, required=True)

    def scan():
        scanner.scan(b"AranyaSetu clean upload check")
        try:
            scanner.scan(EICAR)
        except MalwareDetectedError:
            return "clean file accepted, EICAR test file rejected"
        raise RuntimeError("EICAR test file was not detected")

    report.run("ClamAV malware scanning", scan)


def check_storage(report, settings, role):
    def round_trip():
        from app.services.storage import create_storage

        storage = create_storage(settings)
        payload = secrets.token_bytes(32)
        key = storage.put(payload, ".smoke")
        try:
            if storage.read(key) != payload:
                raise RuntimeError("read-back content differs")
        finally:
            storage.delete(key)
        return f"{settings.upload_storage_backend} backend writable"

    report.run("Private storage", round_trip)
    if settings.upload_storage_backend.casefold() != "local":
        return
    shared = Path(settings.secure_upload_dir) / SHARED_FILE
    if role == "api":
        shared.write_text("written by api", encoding="utf-8")
        report.ok("Shared upload volume", "api wrote the cross-container check file")
    elif shared.exists():
        report.ok("Shared upload volume", "worker can read the file written by api")
    else:
        report.warn("Shared upload volume", "run the api check first, then rerun this worker check")


def check_http(report, settings):
    import httpx

    base = "http://127.0.0.1:8000"
    with httpx.Client(base_url=base, timeout=15) as client:
        report.run("HTTP liveness", lambda: f"/health {client.get('/health').raise_for_status().status_code}")
        report.run("HTTP readiness", lambda: f"/health/ready {client.get('/health/ready').raise_for_status().status_code}")

        def pages():
            for path in ("/login", "/static/fra/app.js", "/docs"):
                client.get(path).raise_for_status()
            return "login page, FRA workspace script and API docs served"

        report.run("Frontend assets", pages)
        if not settings.demo_auth_enabled:
            report.warn("Sign-in", "demo access-code login is disabled; test OIDC or password sign-in in a browser")
            return

        def sign_in():
            response = client.post("/api/auth/demo-login", json={"access_code": settings.demo_access_code})
            response.raise_for_status()
            session = client.get("/api/auth/session").raise_for_status().json()
            return f"session for {session['external_id']} with role {session['role']}"

        report.run("Sign-in and session cookie", sign_in)

        def atlas():
            body = client.get("/api/fra/atlas/features").raise_for_status().json()
            features = body.get("features", body if isinstance(body, list) else [])
            return f"Atlas returned {len(features)} features"

        report.run("Authenticated GIS API", atlas)


def check_worker_runtime(report, settings):
    weights = Path(settings.land_cover_weights_path)
    if weights.exists():
        report.ok("Land-cover weights", str(weights))
    else:
        report.warn(
            "Land-cover weights",
            "not installed; run: docker compose run --rm --no-deps worker python -m scripts.install_land_cover_model",
        )
    try:
        import torch

        report.ok("PyTorch runtime", torch.__version__)
    except ImportError:
        report.warn("PyTorch runtime", "not installed in this image; land-cover jobs will fail")


def check_ocr(report):
    def recognise():
        import cv2
        import numpy as np

        from app.services.ocr_engine import PaddleOCREngine

        image = np.full((160, 900, 3), 255, dtype=np.uint8)
        cv2.putText(image, "FOREST RIGHTS 2006", (30, 100), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 4)
        result = PaddleOCREngine().extract_page(image)
        if not result.text.strip():
            raise RuntimeError("OCR returned no text for a clear synthetic image")
        return f"recognised {result.text.strip()!r} at {result.confidence:.1f}% confidence"

    report.run("OCR engine", recognise)


def database_comment(engine, value=None):
    with engine.begin() as connection:
        name = connection.execute(text("SELECT current_database()")).scalar()
        if value is not None:
            # COMMENT is a utility statement and cannot take bound parameters.
            # The value is always MARKER_PREFIX + a generated hex token.
            if not re.fullmatch(re.escape(MARKER_PREFIX) + r"[0-9a-f]+", value):
                raise ValueError("unexpected marker format")
            quoted = connection.dialect.identifier_preparer.quote(name)
            connection.execute(text(f"COMMENT ON DATABASE {quoted} IS '{value}'"))
        return connection.execute(text(
            "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = current_database()"
        )).scalar()


def handle_marker(report, settings, engine, write):
    if engine.dialect.name != "postgresql" or settings.upload_storage_backend.casefold() != "local":
        report.warn("Persistence marker", "only supported for PostgreSQL with local private storage")
        return
    path = Path(settings.secure_upload_dir) / MARKER_FILE
    if write:
        token = secrets.token_hex(8)
        database_comment(engine, MARKER_PREFIX + token)
        path.write_text(token, encoding="utf-8")
        report.ok("Persistence marker written", f"token {token}; now recreate the containers and run --check-marker")
        return
    stored = (database_comment(engine) or "").removeprefix(MARKER_PREFIX)
    on_disk = path.read_text(encoding="utf-8").strip() if path.exists() else ""
    if stored and stored == on_disk:
        report.ok("Persistence after restart", f"database and upload volume both kept token {stored}")
    else:
        report.fail("Persistence after restart", "marker missing or mismatched; were volumes removed (down -v)?")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--role", choices=("api", "worker"), default="api")
    parser.add_argument("--ocr", action="store_true", help="also run PaddleOCR (slow on first use)")
    marker = parser.add_mutually_exclusive_group()
    marker.add_argument("--write-marker", action="store_true")
    marker.add_argument("--check-marker", action="store_true")
    args = parser.parse_args()

    report = Report()
    settings = get_settings()
    print(f"AranyaSetu Docker smoke test ({args.role}, ENVIRONMENT={settings.environment})")
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    try:
        check_database(report, engine)
        check_migrations(report, engine)
        check_redis(report, settings)
        check_storage(report, settings, args.role)
        if args.role == "api":
            check_malware_scanner(report, settings)
            check_http(report, settings)
        else:
            check_worker_runtime(report, settings)
        if args.ocr:
            check_ocr(report)
        if args.write_marker or args.check_marker:
            handle_marker(report, settings, engine, write=args.write_marker)
    finally:
        engine.dispose()
    print(f"\n{report.failures} failed, {report.warnings} warnings")
    sys.exit(1 if report.failures else 0)


if __name__ == "__main__":
    main()
