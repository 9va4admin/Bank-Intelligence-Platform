"""
Tests for modules/cts/worker_activities.py — BoundCTSActivities DI wiring.

Covers:
  - Representative bound-method delegation across every DI shape (CBS,
    vault, AI cascade, audit/decision, Kafka, stateful lot manager).
  - build_bound_activities()'s graceful degradation: a config_service that
    fails every lookup must still produce a fully-constructed
    BoundCTSActivities with every dependency at None, never raise.
  - build_bound_activities()'s happy path: a config_service/class stack
    that succeeds must thread real values through to the right builder.
  - The one genuinely stateful piece — per-(bank_ifsc, session_id)
    LotManager caching.
  - activity_list() completeness: exactly the 30 DI-needing activities,
    no duplicates, names matching the real @activity.defn registrations.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

# temporalio is a real installed dependency in this environment (used
# throughout this branch's WorkflowEnvironment-based tests) — @activity.defn
# preserves __name__ via its own internal wraps, so no stubbing is needed
# here, unlike tests/modules/cts/test_worker.py which deliberately exercises
# the _TEMPORAL_AVAILABLE=False fallback path.

from modules.cts.worker_activities import (
    BoundCTSActivities,
    build_bound_activities,
)
# unittest.mock.patch() resolves dotted targets via getattr() on the already-
# imported parent package — these two submodules are only ever imported
# lazily (inside BoundCTSActivities' bound-method bodies), so without an
# explicit import here, patch("modules.cts.workflows.delta_vault_sync_workflow...")
# fails with AttributeError before the submodule has ever been imported once.
import modules.cts.workflows.delta_vault_sync_workflow  # noqa: F401
import modules.cts.workflows.mismatch_resolution_workflow  # noqa: F401
import modules.cts.workflows.activities.smb_forwarding_activities  # noqa: F401
import modules.cts.sub_member.activities  # noqa: F401


def _bound(**overrides):
    return BoundCTSActivities(bank_id="test-bank", **overrides)


class TestBoundMethodDelegation:
    """One representative activity per DI shape — proves the pattern, not
    23 near-identical repeats. activity_list() completeness (below) covers
    the rest structurally."""

    @pytest.mark.asyncio
    async def test_check_cbs_balance_passes_injected_cbs_connector(self):
        fake_cbs = MagicMock()
        bound = _bound(cbs_connector=fake_cbs)
        with patch("modules.cts.workflows.activities.cbs.check_cbs_balance", new=AsyncMock(return_value="RESULT")) as mock_real:
            result = await bound.check_cbs_balance("INPUT")
        mock_real.assert_awaited_once_with("INPUT", cbs_connector=fake_cbs)
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_lookup_pps_passes_injected_pps_vault(self):
        fake_vault = MagicMock()
        bound = _bound(pps_vault=fake_vault)
        with patch("modules.cts.workflows.activities.pps.lookup_pps", new=AsyncMock(return_value="RESULT")) as mock_real:
            result = await bound.lookup_pps("INPUT")
        assert mock_real.await_args.args == ("INPUT",)
        assert mock_real.await_args.kwargs["vault"]._vault is fake_vault     # wrapped only to note why a lookup missed
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_ocr_extract_passes_orchestrator_and_config_service(self):
        fake_orch = MagicMock()
        fake_cfg = MagicMock()
        bound = _bound(orchestrator=fake_orch, config_service=fake_cfg)
        with patch("modules.cts.workflows.activities.ocr.ocr_extract", new=AsyncMock(return_value="RESULT")) as mock_real:
            result = await bound.ocr_extract("INPUT")
        mock_real.assert_awaited_once_with("INPUT", config_service=fake_cfg, orchestrator=fake_orch)
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_synthesise_decision_passes_config_and_kill_switch(self):
        fake_immudb = MagicMock()
        fake_opa = MagicMock()
        bound = _bound(immudb_client=fake_immudb, opa_client=fake_opa)
        with patch("modules.cts.workflows.activities.decision.synthesise_decision", new=AsyncMock(return_value="RESULT")) as mock_real:
            result = await bound.synthesise_decision("INPUT", {"cfg": 1})
        mock_real.assert_awaited_once_with(
            "INPUT", {"cfg": 1},
            kill_switch_status=None,
            immudb_client=fake_immudb,
            opa_client=fake_opa,
        )
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_file_to_ngch_passes_ngch_adapter_and_event_producer(self):
        fake_ngch = MagicMock()
        fake_producer = MagicMock()
        bound = _bound(ngch_adapter=fake_ngch, event_producer=fake_producer)
        with patch("modules.cts.workflows.activities.ngch_filer.file_to_ngch", new=AsyncMock(return_value="RESULT")) as mock_real:
            result = await bound.file_to_ngch("INPUT")
        mock_real.assert_awaited_once_with("INPUT", ngch_adapter=fake_ngch, event_producer=fake_producer)
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_publish_mismatch_hold_passes_event_producer(self):
        fake_producer = MagicMock()
        bound = _bound(event_producer=fake_producer)
        with patch("modules.cts.workflows.mismatch_resolution_workflow.publish_mismatch_hold", new=AsyncMock(return_value="RESULT")) as mock_real:
            result = await bound.publish_mismatch_hold("INPUT")
        mock_real.assert_awaited_once_with("INPUT", event_producer=fake_producer)
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_fetch_delta_stop_payments_passes_positional_bank_and_window(self):
        """DeltaVaultSyncWorkflow calls this with args=[bank_id, window_minutes] — the
        bound method must accept exactly that shape and supply cbs_connector itself,
        since the underlying activity's cbs_client param has no default."""
        fake_cbs = MagicMock()
        bound = _bound(cbs_connector=fake_cbs)
        with patch("modules.cts.workflows.delta_vault_sync_workflow.fetch_delta_stop_payments", new=AsyncMock(return_value=[])) as mock_real:
            result = await bound.fetch_delta_stop_payments("test-bank", 15)
        mock_real.assert_awaited_once_with("test-bank", 15, fake_cbs)
        assert result == []

    @pytest.mark.asyncio
    async def test_update_bloom_filter_passes_positional_deltas_and_bloom_client(self):
        fake_bloom = MagicMock()
        bound = _bound(bloom_client=fake_bloom)
        with patch("modules.cts.workflows.delta_vault_sync_workflow.update_bloom_filter", new=AsyncMock(return_value={"serials_added": 0})) as mock_real:
            result = await bound.update_bloom_filter("test-bank", [], [])
        mock_real.assert_awaited_once_with("test-bank", [], [], fake_bloom)
        assert result == {"serials_added": 0}

    @pytest.mark.asyncio
    async def test_get_kill_switch_status_passes_config_service(self):
        fake_cfg = MagicMock()
        bound = _bound(config_service=fake_cfg)
        with patch("modules.cts.workflows.activities.kill_switch_lookup.get_kill_switch_status", new=AsyncMock(return_value="RESULT")) as mock_real:
            result = await bound.get_kill_switch_status("INPUT")
        mock_real.assert_awaited_once_with("INPUT", config_service=fake_cfg)
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_validate_smb_forwarding_window_passes_db_pool(self):
        fake_db = MagicMock()
        bound = _bound(db_pool=fake_db)
        with patch(
            "modules.cts.workflows.activities.smb_forwarding_activities.validate_smb_forwarding_window",
            new=AsyncMock(return_value="RESULT"),
        ) as mock_real:
            result = await bound.validate_smb_forwarding_window("CHQ-001", "sb-bank", "smb-001", "2026-01-01T00:00:00Z")
        mock_real.assert_awaited_once_with("CHQ-001", "sb-bank", "smb-001", "2026-01-01T00:00:00Z", db=fake_db)
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_write_smb_forwarding_audit_passes_immudb_client(self):
        fake_immudb = MagicMock()
        bound = _bound(immudb_client=fake_immudb)
        with patch(
            "modules.cts.workflows.activities.smb_forwarding_activities.write_smb_forwarding_audit",
            new=AsyncMock(return_value="RESULT"),
        ) as mock_real:
            result = await bound.write_smb_forwarding_audit("fwd-1", "sb-bank", "STP_CONFIRM", "COMPLETED")
        mock_real.assert_awaited_once_with("fwd-1", "sb-bank", "STP_CONFIRM", "COMPLETED", immudb_client=fake_immudb)
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_notify_sub_member_return_passes_event_producer(self):
        fake_producer = MagicMock()
        bound = _bound(event_producer=fake_producer)
        with patch(
            "modules.cts.sub_member.activities.notify_sub_member_return",
            new=AsyncMock(return_value="RESULT"),
        ) as mock_real:
            result = await bound.notify_sub_member_return(
                "CHQ-001", "sb-bank", "smb-001", "SIGNATURE_MISMATCH", "STP_RETURN", "₹[1L-5L]", "0001",
            )
        mock_real.assert_awaited_once_with(
            "CHQ-001", "sb-bank", "smb-001", "SIGNATURE_MISMATCH", "STP_RETURN", "₹[1L-5L]", "0001",
            event_producer=fake_producer,
        )
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_check_return_rate_shield_passes_db_producer_and_immudb(self):
        fake_db = MagicMock()
        fake_producer = MagicMock()
        fake_immudb = MagicMock()
        bound = _bound(db_pool=fake_db, event_producer=fake_producer, immudb_client=fake_immudb)
        with patch(
            "modules.cts.sub_member.activities.check_return_rate_shield",
            new=AsyncMock(return_value="RESULT"),
        ) as mock_real:
            result = await bound.check_return_rate_shield("sb-bank", "smb-001", "2026-01-01", "MORNING")
        mock_real.assert_awaited_once_with(
            "sb-bank", "smb-001", "2026-01-01", "MORNING",
            mock_shield_status=None, db=fake_db, event_producer=fake_producer, immudb_client=fake_immudb,
        )
        assert result == "RESULT"


class TestLotManagerCaching:
    def test_same_session_returns_same_lot_manager_instance(self):
        bound = _bound()
        m1 = bound._get_or_create_lot_manager("SBIN0001234", "session-1")
        m2 = bound._get_or_create_lot_manager("SBIN0001234", "session-1")
        assert m1 is m2

    def test_different_session_returns_different_lot_manager_instance(self):
        bound = _bound()
        m1 = bound._get_or_create_lot_manager("SBIN0001234", "session-1")
        m2 = bound._get_or_create_lot_manager("SBIN0001234", "session-2")
        assert m1 is not m2

    def test_different_bank_ifsc_same_session_id_are_isolated(self):
        bound = _bound()
        m1 = bound._get_or_create_lot_manager("SBIN0001234", "session-1")
        m2 = bound._get_or_create_lot_manager("HDFC0005678", "session-1")
        assert m1 is not m2

    @pytest.mark.asyncio
    async def test_create_lot_entry_reuses_cached_manager_across_calls(self):
        """Two instruments in the same session must land in sequentially
        assigned lots — proving create_lot_entry actually reuses the cached
        LotManager rather than constructing a fresh (always-first-lot) one
        per call."""
        bound = _bound()

        class _FakeInput:
            def __init__(self, instrument_id):
                self.instrument_id = instrument_id
                self.bank_ifsc = "SBIN0001234"
                self.session_id = "session-1"

        r1 = await bound.create_lot_entry(_FakeInput("INSTR-1"))
        r2 = await bound.create_lot_entry(_FakeInput("INSTR-2"))
        # Same LotManager instance underneath => same lot until it fills up
        assert r1.lot_number == r2.lot_number


class TestVisionActivitiesReceiveClientAndConfig:
    """Real bug found 2026-09-21: Temporal drops type hints when an activity has
    more parameters than payloads, so check_security_features (extra
    vllm_client/config_service/langfuse params) received a plain dict and
    crashed. It must be a bound method taking only `inp`, with DI injected."""

    @pytest.mark.asyncio
    async def test_check_security_features_bound_and_injected(self):
        fake_vllm, fake_cfg = MagicMock(), MagicMock()
        bound = _bound(vision_vllm_client=fake_vllm, config_service=fake_cfg)
        with patch("modules.cts.workflows.activities.security_features.check_security_features",
                   new=AsyncMock(return_value="RESULT")) as mock_real:
            result = await bound.check_security_features({"instrument_id": "i", "bank_id": "b", "image_url": "u"})
        args, kwargs = mock_real.await_args
        assert args[0].bank_id == "b"          # dict coerced to the pydantic model
        assert kwargs == {"vllm_client": fake_vllm, "config_service": fake_cfg}
        assert result == "RESULT"

    @pytest.mark.asyncio
    async def test_detect_signatures_receives_config_service_for_cloud_fallback(self):
        fake_vllm, fake_cfg = MagicMock(), MagicMock()
        bound = _bound(vision_vllm_client=fake_vllm, config_service=fake_cfg)
        with patch("modules.cts.workflows.activities.detect_signatures.detect_signatures",
                   new=AsyncMock(return_value="RESULT")) as mock_real:
            await bound.detect_signatures({"instrument_id": "i", "bank_id": "b", "image_url": "u"})
        assert mock_real.await_args.kwargs == {"vllm_client": fake_vllm, "config_service": fake_cfg}


class TestVerifySignatureGetsEmbedder:
    @pytest.mark.asyncio
    async def test_embedding_model_injected(self):
        emb, vault, cfg = MagicMock(), MagicMock(), MagicMock()
        bound = _bound(embedding_model=emb, signature_vault=vault, config_service=cfg)
        with patch("modules.cts.workflows.activities.signature.verify_signature",
                   new=AsyncMock(return_value="R")) as real:
            assert await bound.verify_signature("INP") == "R"
        assert real.await_args.kwargs["embedding_model"] is emb


class TestMismatchActivitiesRegistered:
    """persist_mismatch_hold_db / resolve_mismatch_db were imported and listed
    but never registered with the Worker, so MismatchResolutionWorkflow could
    not run. They need db_pool, so they must be bound methods."""

    @pytest.mark.asyncio
    async def test_persist_mismatch_hold_db_bound_with_pool(self):
        pool = MagicMock()
        bound = _bound(db_pool=pool)
        with patch("modules.cts.workflows.mismatch_resolution_workflow.persist_mismatch_hold_db",
                   new=AsyncMock(return_value="R")) as real:
            assert await bound.persist_mismatch_hold_db("INP") == "R"
        real.assert_awaited_once_with("INP", db_pool=pool)

    @pytest.mark.asyncio
    async def test_resolve_mismatch_db_bound_with_pool(self):
        pool = MagicMock()
        bound = _bound(db_pool=pool)
        with patch("modules.cts.workflows.mismatch_resolution_workflow.resolve_mismatch_db",
                   new=AsyncMock(return_value="R")) as real:
            assert await bound.resolve_mismatch_db("INP") == "R"
        real.assert_awaited_once_with("INP", db_pool=pool)

    def test_registered_in_activity_list(self):
        names = {a.__name__ for a in _bound().activity_list()}
        assert {"persist_mismatch_hold_db", "resolve_mismatch_db"} <= names


class TestActivityListCompleteness:
    def test_returns_exactly_64_bound_methods(self):
        bound = _bound()
        activities = bound.activity_list()
        assert len(activities) == 64

    def test_no_duplicate_names(self):
        bound = _bound()
        names = [a.__name__ for a in bound.activity_list()]
        assert len(names) == len(set(names))

    def test_every_entry_is_a_bound_method_of_this_instance(self):
        bound = _bound()
        for a in bound.activity_list():
            assert a.__self__ is bound


class TestBuildBoundActivitiesGracefulDegradation:
    @pytest.mark.asyncio
    async def test_every_dependency_none_when_config_service_fails_everything(self):
        """A config_service that raises/returns garbage for every lookup must
        never prevent BoundCTSActivities from being constructed — every
        dependency degrades to None independently, matching the activities'
        own None-safe fallback paths."""
        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=Exception("no such key"))
        fake_cfg.get_secret = AsyncMock(side_effect=Exception("vault unreachable"))
        fake_cfg.get = AsyncMock(side_effect=Exception("layer 3 unreachable"))
        fake_cfg.get_ai_config = AsyncMock(side_effect=Exception("layer 3 unreachable"))

        bound = await build_bound_activities("test-bank", fake_cfg)

        assert bound._cbs_connector is None
        assert bound._redis_client is None
        assert bound._immudb_client is None
        assert bound._event_producer is None
        assert bound._ngch_adapter is None
        assert bound._opa_client is None
        assert bound._orchestrator is None
        assert bound._fraud_vllm_client is None
        assert bound._signature_vault is None
        assert bound._pps_vault is None
        assert bound._db_pool is None
        # Bloom client is constructed even with no Redis backing (its own
        # add_bulk/initialize calls are internally None-safe) — see
        # CanceledLeafBloom.initialize()'s own try/except.
        assert bound._bloom_client is not None

    @pytest.mark.asyncio
    async def test_never_raises_even_when_every_builder_fails(self):
        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=Exception("boom"))
        fake_cfg.get_secret = AsyncMock(side_effect=Exception("boom"))
        fake_cfg.get = AsyncMock(side_effect=Exception("boom"))
        fake_cfg.get_ai_config = AsyncMock(side_effect=Exception("boom"))

        # Must not raise.
        bound = await build_bound_activities("test-bank", fake_cfg)
        assert isinstance(bound, BoundCTSActivities)


class TestBuildBoundActivitiesHappyPath:
    @pytest.mark.asyncio
    async def test_signature_and_pps_vaults_skipped_without_pepper(self):
        """Both vaults hash account numbers with the bank's PII pepper — if
        the pepper secret can't be fetched, constructing a vault that would
        silently hash with an empty pepper is worse than not constructing it
        at all (every existing lookup would miss against real vault data)."""
        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=Exception("no platform config"))
        fake_cfg.get_secret = AsyncMock(side_effect=Exception("no pepper"))
        fake_cfg.get = AsyncMock(side_effect=Exception("no layer 3"))
        fake_cfg.get_ai_config = AsyncMock(side_effect=Exception("no layer 3"))

        bound = await build_bound_activities("test-bank", fake_cfg)

        assert bound._signature_vault is None
        assert bound._pps_vault is None

    @pytest.mark.asyncio
    async def test_bloom_client_uses_configured_capacity_and_fpr(self):
        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=Exception("no platform config"))
        fake_cfg.get_secret = AsyncMock(side_effect=Exception("no secrets"))

        async def _get(key):
            if key == "vault.bloom_expected_items":
                return 250_000
            if key == "vault.bloom_false_positive_rate":
                return 0.0005
            raise Exception(f"unconfigured key: {key}")

        fake_cfg.get = AsyncMock(side_effect=_get)
        fake_cfg.get_ai_config = AsyncMock(side_effect=Exception("no layer 3"))

        bound = await build_bound_activities("test-bank", fake_cfg)

        assert bound._bloom_client.expected_items == 250_000
        assert bound._bloom_client.false_positive_rate == 0.0005


class TestCBSConnectorSelection:
    @pytest.mark.asyncio
    async def test_unknown_connector_type_degrades_to_none(self):
        from modules.cts.worker_activities import _build_cbs_connector

        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=lambda k: {
            "cbs.connector.type": "some_unsupported_cbs",
            "cbs.base_url": "https://cbs.example.internal",
        }[k])

        connector = await _build_cbs_connector(fake_cfg, "test-bank")
        assert connector is None

    @pytest.mark.asyncio
    async def test_finacle_connector_constructed_and_connected(self):
        from modules.cts.worker_activities import _build_cbs_connector

        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=lambda k: {
            "cbs.connector.type": "finacle",
            "cbs.base_url": "https://cbs.example.internal",
        }[k])

        fake_connector_instance = MagicMock()
        fake_connector_cls = MagicMock(return_value=fake_connector_instance)

        with patch("shared.cbs_connector.finacle.FinacleCBSConnector", fake_connector_cls),              patch("modules.cts.worker_activities._get_pii_pepper", new=AsyncMock(return_value="pep")):
            connector = await _build_cbs_connector(fake_cfg, "test-bank")

        fake_connector_cls.assert_called_once_with(
            base_url="https://cbs.example.internal", bank_id="test-bank", pepper="pep")
        fake_connector_instance.connect.assert_called_once_with()  # sync, not awaited
        assert connector is fake_connector_instance


class TestBuildDbPool:
    @pytest.mark.asyncio
    async def test_degrades_to_none_when_dsn_unavailable(self):
        from modules.cts.worker_activities import _build_db_pool

        fake_cfg = MagicMock()
        fake_cfg.get_secret = AsyncMock(side_effect=Exception("Vault unreachable"))

        pool = await _build_db_pool(fake_cfg)
        assert pool is None

    @pytest.mark.asyncio
    async def test_creates_pool_with_established_sizing_convention(self):
        from modules.cts.worker_activities import _build_db_pool
        from shared.db.codecs import register_lenient_codecs

        fake_cfg = MagicMock()
        fake_cfg.get_secret = AsyncMock(return_value="postgresql://user:pass@host/cts")

        fake_pool = MagicMock()
        with patch("asyncpg.create_pool", new=AsyncMock(return_value=fake_pool)) as mock_create_pool:
            pool = await _build_db_pool(fake_cfg)

        mock_create_pool.assert_awaited_once_with(
            dsn="postgresql://user:pass@host/cts", min_size=2, max_size=10, command_timeout=30,
            init=register_lenient_codecs,
        )
        assert pool is fake_pool


class TestBuildImmudbClient:
    """Regression: the real ImmudbClient only exposes a sync write_event()
    with collection fixed at connect-time; every activity that receives
    immudb_client (write_audit.py, etc.) calls an async
    .write(collection=, event_type=, bank_id=, ...) -- _build_immudb_client
    must return something with that shape, not the raw sync client."""

    @pytest.mark.asyncio
    async def test_returns_none_on_connect_failure(self):
        from modules.cts.worker_activities import _build_immudb_client

        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=Exception("not configured"))

        client = await _build_immudb_client(fake_cfg, "test-bank")
        assert client is None

    @pytest.mark.asyncio
    async def test_returns_object_with_async_write_method(self):
        from modules.cts.worker_activities import _build_immudb_client
        from shared.audit.immudb_writer import AsyncImmudbWriter

        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=lambda k: {
            "immudb.host": "immudb.internal", "immudb.port": "3322",
        }[k])
        fake_cfg.get_secret = AsyncMock(return_value="dummy-credential")

        with patch("shared.audit.immudb_client.ImmudbClient.connect", return_value=None):
            client = await _build_immudb_client(fake_cfg, "test-bank")

        assert isinstance(client, AsyncImmudbWriter)

    @pytest.mark.asyncio
    async def test_wrapped_client_write_is_awaitable_and_matches_write_audit_contract(self):
        """End-to-end shape check: exactly the call write_audit.py makes."""
        from modules.cts.worker_activities import _build_immudb_client

        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=lambda k: {
            "immudb.host": "immudb.internal", "immudb.port": "3322",
        }[k])
        fake_cfg.get_secret = AsyncMock(return_value="dummy-credential")

        with patch("shared.audit.immudb_client.ImmudbClient.connect", return_value=None), \
             patch("shared.audit.immudb_client.ImmudbClient.write_event",
                   return_value={"tx_id": 99}) as mock_write_event:
            client = await _build_immudb_client(fake_cfg, "test-bank")
            tx_id = await client.write(
                collection="cts_test-bank", event_type="CTS_NGCH_FILED_CONFIRM",
                bank_id="test-bank", instrument_id="CHQ-1", payload={"decision": "CONFIRM"},
            )

        assert tx_id == "99"
        mock_write_event.assert_called_once()


class TestVisionClientInterface:
    """Real bug: worker bound HeadroomVLLMClient (exposes .chat()) but the vision
    activities call OpenAI-style .chat.completions.create(), so every vision
    call raised "'function' object has no attribute 'completions'"."""

    @pytest.mark.asyncio
    async def test_vision_client_exposes_openai_chat_completions(self):
        from modules.cts.worker_activities import _build_vision_vllm_client
        cfg = MagicMock()
        cfg.get = AsyncMock(return_value="http://vllm.internal:8000")
        client = await _build_vision_vllm_client(cfg)
        assert client is not None
        assert callable(client.chat.completions.create)


class TestInwardWorkflowActivitiesRegistered:
    """ChequeProcessingWorkflow calls validate_cheque_series and validate_ifsc, but the
    worker never registered them -> any cheque that reached step 7 failed the workflow
    with 'Activity function ... is not registered on this worker'."""

    @pytest.mark.asyncio
    async def test_validate_cheque_series_bound_with_leaf_vault_cbs_config(self):
        vault, cbs, cfg = MagicMock(), MagicMock(), MagicMock()
        bound = _bound(cheque_leaf_vault=vault, cbs_connector=cbs, config_service=cfg)
        with patch("modules.cts.workflows.activities.cheque_series.validate_cheque_series",
                   new=AsyncMock(return_value="R")) as real:
            assert await bound.validate_cheque_series({"instrument_id": "i", "bank_id": "b",
                                                       "account_number": "a", "cheque_number": "c"}) == "R"
        assert real.await_args.kwargs == {"cbs_connector": cbs, "cheque_leaf_vault": vault, "config_service": cfg}
        assert real.await_args.args[0].bank_id == "b"

    @pytest.mark.asyncio
    async def test_validate_ifsc_bound_with_db_backed_repo(self):
        bound = _bound(db_pool=MagicMock())
        with patch("modules.cts.workflows.activities.ifsc_validator.validate_ifsc",
                   new=AsyncMock(return_value="R")) as real:
            assert await bound.validate_ifsc("INP") == "R"
        assert real.await_args.kwargs["repo"] is not None

    def test_both_in_activity_list(self):
        names = {a.__name__ for a in _bound().activity_list()}
        assert {"validate_cheque_series", "validate_ifsc"} <= names


class TestPolicyEngineIsDefault:
    """CLAUDE.md §2.6: no OPA container by default — the in-process PolicyEngine is bound
    unless a bank explicitly sets opa.url."""

    @pytest.mark.asyncio
    async def test_policy_engine_when_no_opa_url(self):
        from modules.cts.worker_activities import _build_opa_client
        from shared.config.config_service import ConfigKeyNotFoundError
        from shared.policy_engine import PolicyEngine
        cfg = MagicMock()
        cfg.get_platform = MagicMock(side_effect=ConfigKeyNotFoundError("opa.url"))
        assert isinstance(await _build_opa_client(cfg), PolicyEngine)

    @pytest.mark.asyncio
    async def test_external_opa_only_when_url_set(self):
        from modules.cts.worker_activities import _build_opa_client
        from shared.opa_client import OPAClient
        cfg = MagicMock()
        cfg.get_platform = MagicMock(return_value="http://opa.bank.internal:8181")
        assert isinstance(await _build_opa_client(cfg), OPAClient)


class TestSynthesiseDecisionConfigShape:
    """Found live: with no config passed, the bound method used get_cts_config (keys
    prefixed 'cts.') but decision.py reads bare keys like config['ocr_min_confidence']
    -> KeyError on every cheque that reached the decision step."""

    @pytest.mark.asyncio
    async def test_empty_config_loads_bare_key_workflow_thresholds(self):
        cfg = MagicMock()
        cfg.get_workflow_thresholds = AsyncMock(return_value={"ocr_min_confidence": 0.9})
        cfg.get_cts_config = AsyncMock(return_value={"cts.ocr_min_confidence": 0.9})
        inp = MagicMock(bank_id="kbl")
        bound = _bound(config_service=cfg)
        with patch("modules.cts.workflows.activities.decision.synthesise_decision",
                   new=AsyncMock(return_value="R")) as real:
            await bound.synthesise_decision(inp, {})
        assert real.await_args.args[1] == {"ocr_min_confidence": 0.9}


class TestNgchStandInSelection:
    @pytest.mark.asyncio
    async def test_dev_stub_when_platform_flag_set(self):
        from modules.cts.worker_activities import _build_ngch_adapter
        from modules.cts.mcp.dev_stub_ngch import DevStubNGCHAdapter
        cfg = MagicMock()
        cfg.get_platform = MagicMock(side_effect=lambda k: {"ngch.dev_stub": "true"}[k])
        import os
        os.environ["ASTRA_ENV"] = "development"
        assert isinstance(await _build_ngch_adapter(cfg, "kbl"), DevStubNGCHAdapter)


class TestPublicDependencyProperties:
    """worker.run_worker hands these to the human-review consumer; missing property
    would raise AttributeError at worker startup."""

    def test_db_pool_property_exposed(self):
        pool = MagicMock()
        assert _bound(db_pool=pool).db_pool is pool


class TestVaultBuildersGetDbPoolAndAccountVaultExists:
    """Signature/PPS vaults were built without a db_pool, so their write-through to
    YugabyteDB never happened (Redis-only, lost on flush). The worker also never built
    an AccountVault at all, so payee-account lookups always missed."""

    def test_signature_and_pps_vaults_receive_db_pool(self):
        from modules.cts.worker_activities import _build_signature_vault, _build_pps_vault
        pool = MagicMock()
        assert _build_signature_vault("kbl", "pep", MagicMock(), pool)._db_pool is pool
        assert _build_pps_vault("kbl", "pep", MagicMock(), pool)._db_pool is pool

    def test_account_vault_built_with_pool_and_redis(self):
        from modules.cts.worker_activities import _build_account_vault
        pool = MagicMock()
        v = _build_account_vault("kbl", "pep", MagicMock(), pool)
        assert v is not None and v._db_pool is pool

    def test_account_vault_skipped_without_pepper(self):
        from modules.cts.worker_activities import _build_account_vault
        assert _build_account_vault("kbl", "", MagicMock(), MagicMock()) is None

    def test_account_vault_is_exposed_to_activities(self):
        av = MagicMock()
        assert _bound(account_vault=av).di_dependencies()["account_vault"] is av


class TestWorkerMinioHonoursSecureFlag:
    """The worker hard-coded secure=True, so against a plain-HTTP MinIO every worker-side MinIO call
    failed with an SSL error (lot store, corpus, buckets). The API already reads minio.secure."""

    @pytest.mark.asyncio
    async def test_secure_false_when_platform_flag_false(self):
        from modules.cts.worker_activities import _build_minio_client
        cfg = MagicMock()
        cfg.get_secret = AsyncMock(side_effect=lambda k: {"minio.endpoint": "localhost:19000",
                                   "minio.access_key": "a", "minio.secret_key": "s"}[k])
        cfg.get_platform = MagicMock(return_value="false")
        with patch("shared.storage.minio_client.MinioObjectStore") as store_cls:
            await _build_minio_client(cfg)
        assert store_cls.call_args.kwargs["secure"] is False

    @pytest.mark.asyncio
    async def test_secure_true_by_default_when_flag_absent(self):
        from modules.cts.worker_activities import _build_minio_client
        from shared.config.exceptions import ConfigKeyNotFoundError
        cfg = MagicMock()
        cfg.get_secret = AsyncMock(return_value="x")
        cfg.get_platform = MagicMock(side_effect=ConfigKeyNotFoundError("minio.secure"))
        with patch("shared.storage.minio_client.MinioObjectStore") as store_cls:
            await _build_minio_client(cfg)
        assert store_cls.call_args.kwargs["secure"] is True


class TestWorkerRegistersItsStoreForImageFetching:
    """fetch_image_bytes resolves s3:// through a default store. Found live: the worker built its MinIO
    client but never registered it, so the fetcher fell back to an uninitialised global config and every
    s3:// image failed ('config_service.initialise() has not been awaited')."""

    @pytest.mark.asyncio
    async def test_built_minio_client_becomes_the_default_image_store(self):
        from modules.cts.worker_activities import _build_minio_client
        from shared.storage import image_fetch
        from shared.config.exceptions import ConfigKeyNotFoundError
        cfg = MagicMock()
        cfg.get_secret = AsyncMock(return_value="x")
        cfg.get_platform = MagicMock(side_effect=ConfigKeyNotFoundError("minio.secure"))
        image_fetch.configure_default_store(None)
        with patch("shared.storage.minio_client.MinioObjectStore") as store_cls:
            client = await _build_minio_client(cfg)
        assert image_fetch._default_store is client is store_cls.return_value


class TestBuildHsmSigner:
    """Real live run: VaultTransitSigner.from_env() has no Vault Transit key in dev, so
    _build_hsm_signer returned None, and NGCHSigner crashed with 'NoneType' object has no attribute 'sign'
    the first time a real outward lot reached HSM signing. In ASTRA_ENV=development, fall back to
    DevStubHSMSigner instead of None."""

    def test_falls_back_to_dev_stub_when_vault_unavailable_in_development(self, monkeypatch):
        monkeypatch.setenv("ASTRA_ENV", "development")
        from modules.cts.worker_activities import _build_hsm_signer
        from shared.hsm.dev_stub_hsm import DevStubHSMSigner

        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=Exception("no vault key configured"))
        signer = _build_hsm_signer(fake_cfg, "kbl")
        assert isinstance(signer, DevStubHSMSigner)
        assert len(signer.sign(b"x")) == 256

    def test_returns_none_outside_development_when_vault_unavailable(self, monkeypatch):
        monkeypatch.setenv("ASTRA_ENV", "production")
        from modules.cts.worker_activities import _build_hsm_signer

        fake_cfg = MagicMock()
        fake_cfg.get_platform = MagicMock(side_effect=Exception("no vault key configured"))
        assert _build_hsm_signer(fake_cfg, "kbl") is None


class TestBuildFraudModel:
    @pytest.mark.asyncio
    async def test_no_path_configured_means_rule_fallback(self):
        from modules.cts.worker_activities import _build_fraud_model
        cs = MagicMock(); cs.get = AsyncMock(return_value=None)
        assert await _build_fraud_model(cs) == (None, None)

    @pytest.mark.asyncio
    async def test_config_error_means_rule_fallback(self):
        from modules.cts.worker_activities import _build_fraud_model
        cs = MagicMock(); cs.get = AsyncMock(side_effect=RuntimeError("no key"))
        assert await _build_fraud_model(cs) == (None, None)

    @pytest.mark.asyncio
    async def test_valid_path_loads_a_labelled_synthetic_model(self, tmp_path):
        from modules.cts.fraud_model import train_standin_model
        from modules.cts.worker_activities import _build_fraud_model
        p = str(tmp_path / "m.json"); train_standin_model(p, seed=1, n=800)
        cs = MagicMock(); cs.get = AsyncMock(return_value=p)
        model, explainer = await _build_fraud_model(cs)
        assert model is not None and explainer is not None and model.synthetic is True


class TestSignatureVerifierProvenance:
    """The signature result must say whether the verifier behind it is a trained model."""

    @pytest.mark.asyncio
    async def test_untrained_embedder_marks_result_untrained(self):
        from unittest.mock import patch
        from modules.cts.workflows.activities.signature import SignatureActivityResult
        class Generic:            # no `trained` attribute, like the ImageNet stand-in
            MODEL_LABEL = "resnet18-imagenet-generic"
        bound = _bound()
        bound._embedding_model = Generic()
        fake = AsyncMock(return_value=SignatureActivityResult(outcome="PROCEED", match_score=0.97))
        with patch("modules.cts.workflows.activities.signature.verify_signature", new=fake):
            r = await bound.verify_signature(MagicMock())
        assert r.verifier_trained is False and r.verifier == "resnet18-imagenet-generic"

    @pytest.mark.asyncio
    async def test_trained_embedder_marks_result_trained(self):
        from unittest.mock import patch
        from modules.cts.workflows.activities.signature import SignatureActivityResult
        class Siamese:
            MODEL_LABEL = "siamese-v1"; trained = True
        bound = _bound()
        bound._embedding_model = Siamese()
        fake = AsyncMock(return_value=SignatureActivityResult(outcome="PROCEED", match_score=0.97))
        with patch("modules.cts.workflows.activities.signature.verify_signature", new=fake):
            r = await bound.verify_signature(MagicMock())
        assert r.verifier_trained is True


# The vault must be keyed by the embedder that is actually running.
def test_signature_vault_is_built_with_the_embedder_version():
    from unittest.mock import MagicMock
    from modules.cts.worker_activities import _build_signature_vault
    vault = _build_signature_vault("kbl", "pepper", MagicMock(), None, embedder_version="modelB@2")
    assert vault._embedder_version == "modelB@2"
