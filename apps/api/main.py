"""
ASTRA API Gateway — FastAPI application entry point.

Lifespan wiring:
  - Redis CTS cluster (signature vault, PPS vault, session cache, rate limiting, distributed locks)
  - Kafka producer: cts-producer (cts.* topics)
  - Temporal client (workflow orchestration)
  - Rate limiting middleware (Redis sliding window)
  - Cache invalidation consumer (platform.config.changed → Redis DEL)
  - OTel tracing setup

All state stored on app.state — accessible to route handlers via Request.
"""
import asyncio
import time
import os
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from apps.api.middleware.activity import ActivityMiddleware
from apps.api.middleware.authentication import AuthenticationMiddleware
from apps.api.middleware.rate_limit import RateLimitMiddleware
from apps.api.middleware.security_violations import SecurityViolationMiddleware
from apps.api.routers import audit, admin, notifications
from apps.api.routers import batch, users, mcp_connections, demo, cts_outward_queue, demo_cloud_extract
from apps.api.routers import auth as auth_router
from apps.api.routers import alert_contacts, alert_reviews, alert_risks, alert_routing, alert_silences, alerts, inbox, observability, oncall
from apps.api.routers import branches, processing_units
from apps.api.routers import platform as platform_router
from apps.api.routers import scanner, scanner_configs
from apps.api.routers import vault_upload
from apps.api.vault_wiring import wire_vault_upload
from apps.api.routers import msv
from apps.api.routers import cts_ops
from apps.api.routers import cts_dashboard
from apps.api.routers import cts_smb
from apps.api.routers import cts_holds, cts_bucket_lists
from apps.api.routers import cts_scanner
from apps.api.routers import cts_vault_ops
from apps.api.routers import cts_admin_ops
from apps.api.routers import cts_outward_data
from apps.api.routers import cts_custody
from apps.api.routers import activity as activity_router
from apps.api.routers import cts_reports
from apps.api.routers import cts_outward_core
from apps.api.routers import cts_inward
from shared.config.config_service import config_service
from shared.config.exceptions import ConfigKeyNotFoundError
from shared.config.redis_options import redis_options
from shared.event_bus.producer import EventProducer as KafkaEventProducer
from shared.observability.otel_setup import configure_otel
from shared.auth.session_token import SessionTokenService
from shared.messages import get_message

log = structlog.get_logger()

SERVICE_NAME = "api-gateway"


def _applies_dev_schema(env: str) -> bool:
    """The dev script creates accounts with a published password, so never outside development."""
    return env == "development"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Startup: initialise all infrastructure connections and store on app.state.
    Shutdown: close all connections gracefully.
    """
    log.info("api_gateway.starting", service=SERVICE_NAME)

    # --- OTel (first — so all startup spans are captured) ---
    configure_otel(service_name=SERVICE_NAME, service_version="1.0.0")

    # --- Config service (Layer 3-5) ---
    try:
        await config_service.initialise()
    except Exception as exc:
        log.error("api_gateway.config_service_init_failed", error=str(exc))
        raise
    # Routers read bank settings via request.app.state.config_service; without this they all saw "no config".
    app.state.config_service = config_service

    # --- Session service (RS256 keys from Vault) ---
    # Backs AuthenticationMiddleware: validates the httpOnly session cookie on every
    # request. Degrades gracefully (never crashes startup) — on Vault/key failure,
    # session_service stays None and AuthenticationMiddleware resolves every request
    # as unauthenticated (fail-closed: routes 401 rather than granting access).
    try:
        session_private_key = await config_service.get_secret("auth.session.private_key")
        session_public_key = await config_service.get_secret("auth.session.public_key")
        app.state.session_service = SessionTokenService(
            private_key_pem=session_private_key,
            public_key_pem=session_public_key,
            issuer="astra-auth",
        )
        log.info("api_gateway.session_service_ready")
    except Exception as exc:
        log.error("api_gateway.session_service_failed", error=str(exc))
        app.state.session_service = None

    # --- Redis CTS cluster ---
    # Hosts signature vault, PPS vault, session cache, rate limiting, distributed locks,
    # idempotency keys, dashboard aggregates, audit stream buffer
    try:
        redis_cts_url = await config_service.get_secret("redis.cts.url")
        app.state.redis_cts = aioredis.from_url(
            redis_cts_url,
            encoding="utf-8",
            decode_responses=True,
            max_connections=20,
            **redis_options(config_service.get_platform),
        )
        await app.state.redis_cts.ping()
        log.info("api_gateway.redis_cts_connected")
    except Exception as exc:
        log.error("api_gateway.redis_cts_failed", error=str(exc))
        app.state.redis_cts = None

    # --- Kafka producer: CTS topics (cts.inward, cts.decisions, cts.human_review ...) ---
    kafka_servers = ""  # declared here so cache invalidator section can reference it safely
    try:
        kafka_servers = await config_service.get_secret("kafka.bootstrap_servers")
        app.state.kafka_producer_cts = KafkaEventProducer(
            bootstrap_servers=kafka_servers,
            bank_id=config_service.bank_id,
            module="cts",
        )
        app.state.kafka_producer_cts.connect()
        log.info("api_gateway.kafka_cts_producer_ready")
    except Exception as exc:
        log.error("api_gateway.kafka_cts_producer_failed", error=str(exc))
        app.state.kafka_producer_cts = None
    # Alias for backward compat with cts.py routes that reference kafka_producer
    app.state.kafka_producer = app.state.kafka_producer_cts

    # --- Kafka admin client (ops dashboard — consumer-group lag panels) ---
    # Uses aiokafka AIOKafkaAdminClient so observability.py can await list_consumer_groups().
    # Must be started before yield and closed after. Degrades gracefully when Kafka
    # bootstrap servers unavailable — /v1/ops/system kafka panel returns degraded=True.
    app.state.kafka_admin = None
    if kafka_servers:
        try:
            from aiokafka.admin import AIOKafkaAdminClient  # type: ignore[import]
            _kafka_admin = AIOKafkaAdminClient(bootstrap_servers=kafka_servers)
            await _kafka_admin.start()
            app.state.kafka_admin = _kafka_admin
            log.info("api_gateway.kafka_admin_ready")
        except Exception as exc:
            log.warning("api_gateway.kafka_admin_failed", error=str(exc))
            app.state.kafka_admin = None

    # --- YugabyteDB CTS connection pool (pgbouncer-cts endpoint) ---
    # Used by mcp_connections router (YugabyteDBConnectionStore) and future CTS routers.
    # Isolated from EJ schema — pgbouncer-cts has access to cts schema only.
    try:
        import asyncpg
        from shared.db.codecs import register_lenient_codecs
        db_cts_dsn = await config_service.get_secret("db.cts.dsn")
        app.state.db_pool_cts = await asyncpg.create_pool(
            dsn=db_cts_dsn,
            min_size=2,
            max_size=10,  # matches pgbouncer-cts max_connections per pod
            command_timeout=30,
            init=register_lenient_codecs,
        )
        log.info("api_gateway.db_pool_cts_ready")
        # Development only: create the management tables and demo accounts. Everywhere
        # else the tables come from the Alembic K8s Job and no demo account may exist.
        if _applies_dev_schema(_env):
            try:
                from apps.api.dev_auth_server import _DEV_SCHEMA_DDL  # type: ignore[import]
                async with app.state.db_pool_cts.acquire() as _conn:
                    await _conn.execute(_DEV_SCHEMA_DDL)
                log.info("api_gateway.dev_schema_applied")
            except Exception as _ddl_exc:
                log.warning("api_gateway.dev_schema_failed", error=str(_ddl_exc))
    except Exception as exc:
        log.error("api_gateway.db_pool_cts_failed", error=str(exc))
        app.state.db_pool_cts = None

    # --- Vault Upload: database + per-bank vaults (needs redis_cts and db_pool_cts above) ---
    await wire_vault_upload(app, config_service)

    # --- MinIO object store ---
    # Cheque images (front/rear TIFFs) and CCTV clips are stored in MinIO.
    # The API uses this client to generate presigned download URLs for the
    # human review UI. ensure_required_buckets below sets default server-side
    # encryption on every bucket. Degrades gracefully — image preview unavailable, all other
    # routes unaffected.
    try:
        from shared.storage.minio_client import MinioObjectStore
        minio_endpoint = config_service.get_platform("minio.endpoint")
        minio_access_key = await config_service.get_secret("minio.access_key")
        minio_secret_key = await config_service.get_secret("minio.secret_key")
        minio_secure = config_service.get_platform("minio.secure") in ("true", "True", "1", True)
        try:
            minio_kms_key_id = config_service.get_platform("minio.kms_key_id") or None
        except Exception:
            minio_kms_key_id = None   # no named key: buckets use SSE-S3
        app.state.minio_store = MinioObjectStore(
            endpoint=minio_endpoint,
            access_key=minio_access_key,
            secret_key=minio_secret_key,
            secure=minio_secure,
            kms_key_id=minio_kms_key_id,
        )
        log.info("api_gateway.minio_store_ready", endpoint=minio_endpoint)
        from shared.storage.buckets import ensure_required_buckets
        _failed_buckets = await ensure_required_buckets(app.state.minio_store)
        if _failed_buckets:
            log.warning("api_gateway.buckets_not_ensured", buckets=_failed_buckets)
    except Exception as exc:
        log.error("api_gateway.minio_store_failed", error=str(exc))
        app.state.minio_store = None

    # --- Temporal client ---
    try:
        from temporalio.client import Client as TemporalClient
        from shared.temporal.converter import pydantic_data_converter
        temporal_host = await config_service.get_secret("temporal.host")
        app.state.temporal_client = await TemporalClient.connect(
            temporal_host,
            data_converter=pydantic_data_converter,
        )
        log.info("api_gateway.temporal_connected", host=temporal_host)
    except Exception as exc:
        log.error("api_gateway.temporal_failed", error=str(exc))
        app.state.temporal_client = None

    # --- Auth service (local login → MFA → session) ---
    # Wires AuthService so POST /v1/auth/login is functional in production.
    # YugabyteDBLocalAuthConnector handles ALL entity types (SB/SMB/branch/PU)
    # because platform.local_auth_accounts scopes by bank_id+username, not entity_type.
    # SAML/LDAP connectors are a separate gap (they need their own factory wiring).
    # VaultTOTPSecretStore writes TOTP enrollment secrets to Vault KV v2; falls back
    # to InMemoryTOTPSecretStore if Vault env vars are absent (dev/CI — warns loudly).
    try:
        from shared.auth.connectors.factory import AuthConnectorFactory
        from shared.auth.enrollment_store import YugabyteDBAccountEnrollmentStore
        from shared.auth.mfa import TOTPMFAService
        from shared.auth.mfa_stores import InMemoryTOTPSecretStore, VaultTOTPSecretStore
        from shared.auth.auth_service import AuthService

        _bank_id = config_service.bank_id

        if app.state.db_pool_cts is not None:
            # Layer 2/3 "auth" block (SAML / LDAP per entity). Absent -> None -> local DB auth (dev/POC).
            try:
                _auth_config = await config_service.get("auth")
            except Exception:
                _auth_config = None
            _connector_factory = AuthConnectorFactory(
                bank_id=_bank_id,
                config_service=config_service,
                db_pool=app.state.db_pool_cts,
                auth_config=_auth_config,
            )
            app.state.connector_factory = _connector_factory
            _enrollment_store = YugabyteDBAccountEnrollmentStore(app.state.db_pool_cts)
        else:
            # DB pool unavailable — auth service cannot be built
            raise RuntimeError(get_message("API_DB_POOL_CTS_NOT_AVAILABLE"))

        # TOTP secrets go to Vault — reuse config_service's shared hvac client
        # so we don't open a second Vault connection from the same env vars.
        # Also wires app.state.vault_client for the ops-dashboard /system panel.
        app.state.vault_client = None
        try:
            _vault_client = config_service.get_vault_client()
            app.state.vault_client = _vault_client
            _totp_store = VaultTOTPSecretStore(bank_id=_bank_id, vault_client=_vault_client)
        except Exception as _vault_err:
            log.warning(
                "api_gateway.auth.vault_totp_unavailable",
                error=str(_vault_err),
                fallback="InMemoryTOTPSecretStore — TOTP secrets NOT persisted across restarts",
            )
            _totp_store = InMemoryTOTPSecretStore()

        _mfa = TOTPMFAService(store=_totp_store, issuer="ASTRA")

        import os as _os
        _dev_mode = _os.environ.get("ASTRA_DEV_BYPASS_MFA", "false").lower() == "true"
        app.state.auth_service = AuthService(
            connector_factory=_connector_factory,
            mfa=_mfa,
            session_service=app.state.session_service,
            account_store=_enrollment_store,
            dev_mode=_dev_mode,
            db_pool=getattr(app.state, "db_pool_cts", None),   # records sessions, login events and the user directory (the alert bell reads it)
        )
        log.info("api_gateway.auth_service_ready", bank_id=_bank_id)
    except Exception as exc:
        log.error("api_gateway.auth_service_failed", error=str(exc))
        app.state.auth_service = None

    # --- ImmuDB: API-side audit (branch / PU / scanner-config / bank onboarding ...) ---
    # Routers guard audit writes with `if app.state.immudb_client`; it was never set, so every
    # API-side audit event was silently dropped.
    from shared.audit.immudb_bootstrap import build_sync_immudb_client
    app.state.immudb_client = await build_sync_immudb_client(config_service, config_service.bank_id)

    # --- Cache invalidation consumer (platform.config.changed → Redis DEL) ---
    # Runs in background — Kafka consumer that deletes stale config cache entries
    cache_invalidator_task = None
    try:
        from shared.event_bus.cache_invalidator import CacheInvalidator
        from shared.event_bus.consumer import KafkaEventConsumer
        if app.state.redis_cts is not None and kafka_servers:
            bank_id = config_service.bank_id
            invalidation_consumer = KafkaEventConsumer(
                bootstrap_servers=kafka_servers,
                group_id=f"cg-platform-config-cache-{bank_id}",
                topics=[f"platform.config.changed", f"platform.cache.invalidation"],
            )
            invalidator = CacheInvalidator(
                redis_cts=app.state.redis_cts,
                kafka_consumer=invalidation_consumer,
                bank_id=bank_id,
            )
            cache_invalidator_task = asyncio.create_task(invalidator.run())
            log.info("api_gateway.cache_invalidator_started")
    except Exception as exc:
        log.warning("api_gateway.cache_invalidator_failed", error=str(exc))

    # Outward maker-checker has no workflow to time out a staged decision, so a timer files the overdue ones.
    outward_sweep_task = None
    try:
        from apps.api.routers.cts_outward_data import sweep_overdue_outward

        async def _outward_sweep_loop() -> None:
            while True:
                await asyncio.sleep(60)
                await sweep_overdue_outward(app, config_service.bank_id)

        outward_sweep_task = asyncio.create_task(_outward_sweep_loop())
    except Exception as exc:  # noqa: BLE001
        log.warning("api_gateway.outward_sweep_failed_to_start", error=str(exc))

    # Overdue post-incident reviews and actions are reminded through the same alert path the watchdog uses (one alert, rate-limited, with a recovery notice).
    review_sweep_task = None
    try:
        from modules.cts.health.review_reminders import sweep_overdue_reviews

        async def _review_sweep_loop() -> None:
            while True:
                try:
                    interval = int(await config_service.get("alerting.review_sweep_seconds"))
                except Exception:  # noqa: BLE001
                    interval = 900
                await asyncio.sleep(interval if interval > 0 else 3600)
                send = getattr(app.state, "send_platform_alert", None)
                pool = getattr(app.state, "db_pool_cts", None)
                if interval <= 0 or send is None or pool is None:
                    continue
                try:
                    await sweep_overdue_reviews(pool, config_service.bank_id, config_service, send)
                except Exception as exc:  # noqa: BLE001
                    log.warning("api_gateway.review_sweep_failed", error_type=type(exc).__name__)

        review_sweep_task = asyncio.create_task(_review_sweep_loop())
    except Exception as exc:  # noqa: BLE001
        log.warning("api_gateway.review_sweep_failed_to_start", error=str(exc))

    # The health monitor runs in the worker; if the worker dies nobody mails about it, so the API watches the monitor and mails when it stops.
    watchdog_task = None
    try:
        from modules.cts.health.state_machine import Thresholds
        from modules.cts.health.watchdog import MonitorWatchdog, run_watchdog
        from modules.cts.workflows.activities.platform_health_activities import DispatchAlertInput, dispatch_platform_alert
        from shared.notifications.factory import build_dispatcher

        from shared.alerting.factory import build_alert_auditor

        _wd_dispatcher = await build_dispatcher(config_service, config_service.bank_id, db_pool=getattr(app.state, "db_pool_cts", None))
        from shared.audit.immudb_writer import AsyncImmudbWriter
        _wd_sync = getattr(app.state, "immudb_client", None)
        _wd_writer = AsyncImmudbWriter(_wd_sync) if _wd_sync is not None else None
        _wd_auditor = await build_alert_auditor(config_service, config_service.bank_id, redis=getattr(app.state, "redis_cts", None),
                                                immudb_writer=_wd_writer)

        from modules.cts.workflows.activities.platform_health_activities import record_alert_incident

        app.state.alert_auditor = _wd_auditor          # the alerts API audits acknowledgements through the same trail
        from shared.alerting.factory import build_delivery_engine
        from shared.alerting.factory import build_routing_service
        _wd_routing = build_routing_service(config_service, config_service.bank_id, getattr(app.state, "db_pool_cts", None)) if getattr(app.state, "db_pool_cts", None) is not None else None
        _wd_engine = await build_delivery_engine(config_service, config_service.bank_id, db_pool=getattr(app.state, "db_pool_cts", None),
                                                 dispatcher=_wd_dispatcher, auditor=_wd_auditor)

        async def _wd_send(alert: DispatchAlertInput) -> None:
            recorded = await record_alert_incident(alert, db_pool=getattr(app.state, "db_pool_cts", None), alert_auditor=_wd_auditor)
            from modules.cts.workflows.escalation_control import start_escalation, stop_escalation
            if recorded.incident_id and recorded.created:
                await start_escalation(getattr(app.state, "temporal_client", None), alert.bank_id, recorded.incident_id, started_at=time.time())
            elif recorded.incident_id and recorded.resolved:
                await stop_escalation(getattr(app.state, "temporal_client", None), alert.bank_id, recorded.incident_id, "resolved")
            if recorded.incident_id:
                alert = alert.model_copy(update={"incident_id": recorded.incident_id})
            alert = alert.model_copy(update={"occasion": f"w{int(time.time())}"})
            await dispatch_platform_alert(alert, dispatcher=_wd_dispatcher, config_service=config_service, alert_auditor=_wd_auditor,
                                          delivery_engine=_wd_engine, db_pool=getattr(app.state, "db_pool_cts", None), routing_service=_wd_routing)

        app.state.alert_dispatcher = _wd_dispatcher     # the contacts API sends verification codes through the same dispatcher
        app.state.send_platform_alert = _wd_send       # the real alert path (incident, escalation, routed delivery); the fire drill uses it too
        watchdog_task = asyncio.create_task(run_watchdog(
            lambda: getattr(app.state, "temporal_client", None),
            MonitorWatchdog(config_service.bank_id, thresholds=Thresholds(), stale_after=180.0, send=_wd_send),
        ))
    except Exception as exc:  # noqa: BLE001
        log.warning("api_gateway.monitor_watchdog_failed_to_start", error=str(exc))

    # --- Mount microservice sub-applications --------------------------------
    # Each microservice is a standalone FastAPI app with its own lifespan.
    # Mounted here so the API gateway is the single public entry point (per
    # microservices.md: "api-gateway is the single public entry point — all
    # other services are cluster-internal only").
    # In a production K8s deployment these run as separate Pods; mounting them
    # here is the dev/staging single-process mode and satisfies the wiring
    # contract — they are imported and started as part of the ASTRA runtime.

    # EEH (External Exchange Hub) — branch scanner upload portal + SSE stream
    try:
        from apps.eeh.main import app as _eeh_app
        app.mount("/eeh", _eeh_app)
        log.info("api_gateway.eeh_mounted")
    except Exception as _exc:
        log.warning("api_gateway.eeh_mount_failed", error=str(_exc))

    # Signature Detector — cheque signature region detection (pixel + optional YOLO)
    try:
        from apps.sig_detector.main import app as _sig_app
        app.mount("/sig-detector", _sig_app)
        log.info("api_gateway.sig_detector_mounted")
    except Exception as _exc:
        log.warning("api_gateway.sig_detector_mount_failed", error=str(_exc))

    # Notification Service — Kafka consumer → email/WhatsApp dispatcher
    try:
        from apps.notification_service.main import app as _notif_app
        app.mount("/notification-service", _notif_app)
        log.info("api_gateway.notification_service_mounted")
    except Exception as _exc:
        log.warning("api_gateway.notification_service_mount_failed", error=str(_exc))

    # Audit Service — Redis Streams audit buffer consumer → Immudb writer
    try:
        from apps.audit_service.main import app as _audit_app
        app.mount("/audit-service", _audit_app)
        log.info("api_gateway.audit_service_mounted")
    except Exception as _exc:
        log.warning("api_gateway.audit_service_mount_failed", error=str(_exc))

    # Indic OCR — multi-script Indic cheque field OCR (PaddleOCR / ai4bharat)
    try:
        from apps.indic_ocr.main import app as _indic_app
        app.mount("/indic-ocr", _indic_app)
        log.info("api_gateway.indic_ocr_mounted")
    except Exception as _exc:
        log.warning("api_gateway.indic_ocr_mount_failed", error=str(_exc))

    log.info("api_gateway.ready", service=SERVICE_NAME)

    yield  # --- Application runs here ---

    # --- Shutdown ---
    log.info("api_gateway.shutting_down")

    if watchdog_task:
        watchdog_task.cancel()
        try:
            await asyncio.wait_for(watchdog_task, timeout=5.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    if review_sweep_task:
        review_sweep_task.cancel()
        try:
            await asyncio.wait_for(review_sweep_task, timeout=5.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    if outward_sweep_task:
        outward_sweep_task.cancel()
        try:
            await asyncio.wait_for(outward_sweep_task, timeout=5.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    if cache_invalidator_task:
        cache_invalidator_task.cancel()
        try:
            await asyncio.wait_for(cache_invalidator_task, timeout=5.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    if app.state.redis_cts:
        await app.state.redis_cts.aclose()

    if getattr(app.state, "db_pool_cts", None):
        await app.state.db_pool_cts.close()

    if app.state.kafka_producer_cts:
        app.state.kafka_producer_cts.flush()

    if getattr(app.state, "kafka_admin", None):
        try:
            await app.state.kafka_admin.close()
        except Exception:
            pass

    await config_service.shutdown()
    log.info("api_gateway.stopped")


# Layer 2 values read synchronously at module load (get_platform reads Helm-injected
# env vars — no DB, no async, no initialise() required).
try:
    _env = config_service.get_platform("env")
except ConfigKeyNotFoundError:
    _env = "production"

try:
    _cors_origins = config_service.get_platform("cors.allowed_origins").split(",")
except ConfigKeyNotFoundError:
    if _env in ("development", "staging"):
        _cors_origins = [
            "http://localhost:4000",
            "http://localhost:5173",
            "http://127.0.0.1:4000",
            "http://127.0.0.1:5173",
        ]
    else:
        _cors_origins = ["https://ops.astra.internal"]

app = FastAPI(
    title="ASTRA Bank Intelligence Platform",
    version="1.0.0",
    description="Automated Settlement and Transaction Recognition Architecture",
    docs_url="/docs" if _env in ("development", "staging") else None,
    redoc_url=None,
    lifespan=lifespan,
)

# --- Middleware (order matters: outermost runs first) ---

# CORS — internal ops workstation only (not public internet)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
    allow_headers=["Authorization", "Content-Type", "X-Request-Id", "X-CSRF-Token"],
)

# Activity — notes where the request came from and records signed-in users' actions and downloads. Added early, so it
# runs inside Authentication and sees the verified user.
app.add_middleware(ActivityMiddleware)

# Security violations — catches TenantIsolationError / BankIsolationError, suspends user
# Must be outermost so it catches errors from all inner middleware and route handlers
app.add_middleware(SecurityViolationMiddleware)

# Rate limiting — Redis sliding window, per-bank per-endpoint
app.add_middleware(RateLimitMiddleware)

# Authentication — validates the httpOnly session cookie, sets request.state.user
# (SessionClaims | None) and request.state.bank_id, enforces CSRF on unsafe methods.
# Added last so it is outermost of the four and runs before RateLimitMiddleware —
# rate limiting keys per-bank off request.state.bank_id (see rate_limit.py comment).
# ASTRA-01: this replaces the forgeable per-router test-token backdoor; routers read
# identity only via apps.api.dependencies.require_user_context, never by parsing tokens.
app.add_middleware(AuthenticationMiddleware)

# --- Routers ---
app.include_router(auth_router.router_v1)
app.include_router(activity_router.router_v1)
app.include_router(audit.router_v1)
app.include_router(admin.router_v1)
app.include_router(notifications.router_v1)
app.include_router(batch.router_v1)
app.include_router(users.router_v1)
app.include_router(mcp_connections.router_v1)
app.include_router(cts_outward_queue.router_v1)
app.include_router(demo_cloud_extract.router_v1)
app.include_router(observability.router_v1)
app.include_router(alerts.router_v1)
app.include_router(inbox.router_v1)
app.include_router(alert_routing.router_v1)
app.include_router(oncall.router_v1)
app.include_router(alert_contacts.router_v1)
app.include_router(alert_silences.router_v1)
app.include_router(alert_risks.router_v1)
app.include_router(alert_reviews.router_v1)
app.include_router(branches.router_v1)
app.include_router(processing_units.router_v1)
app.include_router(platform_router.router_v1)
app.include_router(scanner.router_v1)
app.include_router(scanner_configs.router_v1)
app.include_router(vault_upload.router_v1)
app.include_router(msv.router_v1)
app.include_router(cts_ops.router_v1)
app.include_router(cts_dashboard.router_v1)
app.include_router(cts_smb.router_v1)
app.include_router(cts_holds.router_v1)
app.include_router(cts_bucket_lists.router_v1)
app.include_router(cts_scanner.router_v1)
app.include_router(cts_vault_ops.router_v1)
app.include_router(cts_admin_ops.router_v1)
app.include_router(cts_outward_data.router_v1)
app.include_router(cts_custody.router_v1)
app.include_router(cts_reports.router_v1)
app.include_router(cts_outward_core.router_v1)
app.include_router(cts_inward.router_v1)
if _env in ("development", "staging"):
    app.include_router(demo.router_v1)


# --- Exception handlers ---

@app.exception_handler(RequestValidationError)
async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Replace FastAPI's verbose 422 detail with a generic error — prevents schema disclosure."""
    from opentelemetry import trace
    span = trace.get_current_span()
    ctx = span.get_span_context() if span else None
    request_id = format(ctx.trace_id, "032x") if ctx and ctx.is_valid else "unknown"
    return JSONResponse(
        status_code=422,
        content={
            "error_code": "INVALID_REQUEST",
            "message": get_message("API_REQUEST_VALIDATION_FAILED_CHECK_REQU"),
            "request_id": request_id,
        },
    )


# --- Health endpoints (no auth — Kubernetes probes) ---

@app.get("/health/live", include_in_schema=False)
async def liveness():
    return {"status": "ok", "service": SERVICE_NAME}


@app.get("/health/ready", include_in_schema=False)
async def readiness():
    checks = {
        "config_service": config_service._ready,
        "redis_cts": app.state.redis_cts is not None,
        "temporal": app.state.temporal_client is not None,
        "kafka_cts": app.state.kafka_producer_cts is not None,
        "session_service": app.state.session_service is not None,
    }
    # Only config_service and redis_cts are critical — rest degrade gracefully
    critical_healthy = checks["config_service"] and checks["redis_cts"]
    from fastapi.responses import JSONResponse
    return JSONResponse(
        content={"status": "ready" if critical_healthy else "degraded", "checks": checks},
        status_code=200 if critical_healthy else 503,
    )
