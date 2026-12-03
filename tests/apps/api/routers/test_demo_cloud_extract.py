"""
Tests for apps/api/routers/demo_cloud_extract.py — Cloud AI cheque extraction.

This endpoint is a deliberate, temporary exception to the platform's
zero-cloud-LLM rule (see the router's own module docstring) — these tests
verify it still behaves like every other route in the app on the things
that must never be relaxed: real auth required, real error handling,
Vault-backed credentials, never a raw crash on a bad upstream response.
"""
import io
import json
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from unittest.mock import AsyncMock, MagicMock, patch

from shared.auth.rbac import BankType, PermissionLevel, Role, UserContext


def _make_app():
    from apps.api.routers.demo_cloud_extract import router_v1
    app = FastAPI()
    app.include_router(router_v1)
    return app


def _authed_client():
    from apps.api.dependencies import require_user_context
    app = _make_app()
    app.dependency_overrides[require_user_context] = lambda: UserContext(
        user_id="u1", role=Role.OPS_REVIEWER, bank_id="test-bank",
        bank_type=BankType.SB, permission_level=PermissionLevel.EDIT,
    )
    return TestClient(app, raise_server_exceptions=False)


def _real_image_bytes(fmt: str = "PNG") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(buffer, format=fmt)
    return buffer.getvalue()


def _fake_image_file():
    # Real, decodable PNG bytes -- both endpoints run every upload through
    # Pillow now (see _convert_to_png_bytes), so fixtures must be genuine
    # image data, not placeholder text, or every test would 422 before
    # ever reaching the (mocked) Hugging Face call.
    return {"file": ("cheque.png", io.BytesIO(_real_image_bytes("PNG")), "image/png")}


def _fake_tiff_file():
    return {"file": ("cheque.tif", io.BytesIO(_real_image_bytes("TIFF")), "image/tiff")}


def _fake_unreadable_file():
    return {"file": ("cheque.png", io.BytesIO(b"not-an-image-at-all"), "image/png")}


def _mock_hf_response(content: str):
    resp = MagicMock()
    resp.choices = [MagicMock(message=MagicMock(content=content))]
    return resp


class TestAuth:
    def test_requires_auth(self):
        app = _make_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.post("/v1/cts/demo/cloud-extract", files=_fake_image_file())
        assert response.status_code == 401


class TestUnknownModel:
    def test_unknown_model_returns_422(self):
        client = _authed_client()
        response = client.post(
            "/v1/cts/demo/cloud-extract",
            files=_fake_image_file(),
            params={"model": "not-a-real-model"},
        )
        assert response.status_code == 422


class TestHfTokenUnavailable:
    def test_returns_503_when_vault_and_env_both_unavailable(self, monkeypatch):
        monkeypatch.delenv("ASTRA_DEMO_HF_TOKEN", raising=False)
        client = _authed_client()
        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(side_effect=Exception("Vault unreachable")),
        ):
            response = client.post("/v1/cts/demo/cloud-extract", files=_fake_image_file())
        assert response.status_code == 503


class TestHfTokenEnvFallback:
    def test_falls_back_to_env_var_when_vault_unavailable(self, monkeypatch):
        """Vault isn't running in bare local dev (see dev_auth_server.py) --
        ASTRA_DEMO_HF_TOKEN lets the demo work anyway. Real Vault is always
        tried first; this fallback only fires when Vault genuinely fails."""
        monkeypatch.setenv("ASTRA_DEMO_HF_TOKEN", "hf_env_fallback_token")
        client = _authed_client()
        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(side_effect=Exception("Vault unreachable")),
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            client_inst = AsyncMock()
            client_inst.chat.completions.create = AsyncMock(
                return_value=_mock_hf_response(json.dumps({"bank_name": "Env Fallback Bank"}))
            )
            mock_openai_cls.return_value = client_inst

            response = client.post("/v1/cts/demo/cloud-extract", files=_fake_image_file())

        assert response.status_code == 200
        assert response.json()["bank_name"] == "Env Fallback Bank"
        # Confirm the fallback token was actually the one used.
        mock_openai_cls.assert_called_once_with(base_url="https://router.huggingface.co/v1", api_key="hf_env_fallback_token")

    def test_vault_token_preferred_over_env_when_both_available(self, monkeypatch):
        monkeypatch.setenv("ASTRA_DEMO_HF_TOKEN", "hf_env_fallback_token")
        client = _authed_client()

        async def _selective_get_secret(key):
            if key == "demo.hf_token":
                return "hf_vault_token"
            raise Exception(f"not configured: {key}")

        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=_selective_get_secret,
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            client_inst = AsyncMock()
            client_inst.chat.completions.create = AsyncMock(
                return_value=_mock_hf_response(json.dumps({"bank_name": "X"}))
            )
            mock_openai_cls.return_value = client_inst

            client.post("/v1/cts/demo/cloud-extract", files=_fake_image_file())

        mock_openai_cls.assert_called_once_with(base_url="https://router.huggingface.co/v1", api_key="hf_vault_token")


class TestHappyPath:
    def test_returns_parsed_extraction(self):
        client = _authed_client()
        extraction = {
            "bank_name": "State Bank of India",
            "date": "01/07/2026",
            "payee_name": "M/s Sunshine Traders",
            "amount_words": "Ten Thousand Only",
            "amount_numeric": "10000",
            "is_amount_matching": True,
            "account_number": "00123456789",
            "ifsc_code": "SBIN0001234",
            "cheque_number": "000001",
            "micr_code": "400002001",
            "signature_present": True,
            "signature_name": "RAJESH KUMAR",
        }
        def _side_effect(*args, **kwargs):
            # The main whole-image call gets the full JSON. The later
            # zone-crop re-verification calls (_verify_numeric_fields_via_
            # zone_crop) ask a narrow "just the digits" question against a
            # tight crop -- must answer consistently with the amount above,
            # or is_amount_matching's real recompute (see
            # apps/api/routers/demo_cloud_extract.py) correctly flags a
            # mismatch, which is the whole point of that fix and not a bug
            # in it. Distinguish by a keyword unique to each zone prompt.
            # "cropped close-up" only appears in the narrow zone-crop
            # prompts (_verify_numeric_fields_via_zone_crop) -- CLOUD_EXTRACT_PROMPT
            # itself mentions "MICR" several times in its own field
            # descriptions, so checking for that alone false-matches the
            # main whole-image call too.
            prompt_text = str(kwargs.get("messages", args[0] if args else ""))
            if "cropped close-up" in prompt_text:
                if "MICR code line" in prompt_text:
                    return _mock_hf_response("400002001")
                return _mock_hf_response("10000")
            return _mock_hf_response(json.dumps(extraction))

        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(return_value="hf_fake_token"),
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            client_inst = AsyncMock()
            client_inst.chat.completions.create = AsyncMock(side_effect=_side_effect)
            mock_openai_cls.return_value = client_inst

            response = client.post("/v1/cts/demo/cloud-extract", files=_fake_image_file())

        assert response.status_code == 200
        body = response.json()
        assert body["bank_name"] == "State Bank of India"
        assert body["is_amount_matching"] is True
        assert body["model_used"] == "qwen-72b"
        assert body["error"] is None

    def test_is_amount_matching_is_recomputed_not_trusted_from_llm(self):
        """Regression test for the real bug found 2026-09-17 via a 19-cheque
        comparative run: the LLM's self-reported is_amount_matching disagreed
        with the real deterministic parser on 7/19 real cheques (37%) --
        it compares its own two readings against each other and means
        nothing once either has been corrected. The LLM here claims
        is_amount_matching=True for a figures/words pair that genuinely
        does not match -- the real recompute must override it to False."""
        client = _authed_client()
        extraction = {
            "bank_name": "State Bank of India",
            "payee_name": "M/s Sunshine Traders",
            "amount_words": "Ten Thousand Only",
            "amount_numeric": "99999",   # genuinely does not match "Ten Thousand"
            "is_amount_matching": True,  # LLM's self-report -- wrong, must be overridden
            "account_number": "00123456789",
            "ifsc_code": "SBIN0001234",
            "cheque_number": "000001",
            "micr_code": "400002001",
            "signature_present": False,
        }

        def _side_effect(*args, **kwargs):
            prompt_text = str(kwargs.get("messages", args[0] if args else ""))
            if "cropped close-up" in prompt_text:
                if "MICR code line" in prompt_text:
                    return _mock_hf_response("400002001")
                return _mock_hf_response("99999")  # zone-crop confirms the same (wrong-vs-words) figure
            return _mock_hf_response(json.dumps(extraction))

        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(return_value="hf_fake_token"),
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            client_inst = AsyncMock()
            client_inst.chat.completions.create = AsyncMock(side_effect=_side_effect)
            mock_openai_cls.return_value = client_inst

            response = client.post("/v1/cts/demo/cloud-extract", files=_fake_image_file())

        assert response.status_code == 200
        body = response.json()
        assert body["is_amount_matching"] is False

    def test_selected_model_forwarded_to_hf(self):
        client = _authed_client()
        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(return_value="hf_fake_token"),
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            client_inst = AsyncMock()
            create_mock = AsyncMock(return_value=_mock_hf_response(json.dumps({"bank_name": "X"})))
            client_inst.chat.completions.create = create_mock
            mock_openai_cls.return_value = client_inst

            response = client.post(
                "/v1/cts/demo/cloud-extract",
                files=_fake_image_file(),
                params={"model": "gemma-27b"},
            )

        assert response.status_code == 200
        call_kwargs = create_mock.call_args.kwargs
        assert call_kwargs["model"] == "google/gemma-3-27b-it:deepinfra"

    def test_strips_markdown_json_fence(self):
        client = _authed_client()
        fenced = "```json\n" + json.dumps({"bank_name": "Fenced Bank"}) + "\n```"
        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(return_value="hf_fake_token"),
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            client_inst = AsyncMock()
            client_inst.chat.completions.create = AsyncMock(return_value=_mock_hf_response(fenced))
            mock_openai_cls.return_value = client_inst

            response = client.post("/v1/cts/demo/cloud-extract", files=_fake_image_file())

        assert response.status_code == 200
        assert response.json()["bank_name"] == "Fenced Bank"


class TestHfCallFailure:
    def test_returns_502_when_hf_unreachable(self):
        client = _authed_client()
        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(return_value="hf_fake_token"),
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            client_inst = AsyncMock()
            client_inst.chat.completions.create = AsyncMock(side_effect=Exception("HF down"))
            mock_openai_cls.return_value = client_inst

            response = client.post("/v1/cts/demo/cloud-extract", files=_fake_image_file())

        assert response.status_code == 502

    def test_provider_rejection_surfaces_real_reason(self):
        """Regression: a model whose inference provider the account isn't
        authorized for (e.g. Qwen 72B routes through ovhcloud; a token valid
        for featherless-ai can still be rejected there) must not collapse
        into a generic 'unreachable' message -- the real HF rejection reason
        is exactly what a user needs to self-diagnose this."""
        import httpx
        import openai

        client = _authed_client()
        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(return_value="hf_fake_token"),
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            resp = httpx.Response(
                400, request=httpx.Request("POST", "https://router.huggingface.co/v1"),
                json={"error": "Not allowed to POST /ovhcloud/v1/chat/completions for provider ovhcloud"},
            )
            api_error = openai.APIStatusError(
                "Error code: 400 - {'error': 'Not allowed to POST /ovhcloud/v1/chat/completions for provider ovhcloud'}",
                response=resp, body=None,
            )
            client_inst = AsyncMock()
            client_inst.chat.completions.create = AsyncMock(side_effect=api_error)
            mock_openai_cls.return_value = client_inst

            response = client.post(
                "/v1/cts/demo/cloud-extract", files=_fake_image_file(), params={"model": "qwen-72b"},
            )

        assert response.status_code == 502
        detail = response.json()["detail"]
        assert "qwen-72b" in detail
        assert "ovhcloud" in detail


class TestInvalidJsonResponse:
    def test_degrades_gracefully_never_crashes(self):
        client = _authed_client()
        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(return_value="hf_fake_token"),
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            client_inst = AsyncMock()
            client_inst.chat.completions.create = AsyncMock(
                return_value=_mock_hf_response("not valid json at all")
            )
            mock_openai_cls.return_value = client_inst

            response = client.post("/v1/cts/demo/cloud-extract", files=_fake_image_file())

        assert response.status_code == 200
        body = response.json()
        assert body["error"] == "INVALID_JSON_RETURNED"
        assert body["raw_response"] == "not valid json at all"


class TestTiffNormalisedBeforeSend:
    def test_tiff_upload_is_converted_to_png_before_reaching_hf(self):
        """Regression: browsers can't decode TIFF in <img>, and HF vision
        providers aren't guaranteed to accept it either even though the raw
        bytes are technically 'a valid image'. The data URL sent to the
        model must always be real PNG data, regardless of the source
        format the bank's scanner produced."""
        client = _authed_client()
        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(return_value="hf_fake_token"),
        ), patch("openai.AsyncOpenAI") as mock_openai_cls:
            client_inst = AsyncMock()
            create_mock = AsyncMock(return_value=_mock_hf_response(json.dumps({"bank_name": "X"})))
            client_inst.chat.completions.create = create_mock
            mock_openai_cls.return_value = client_inst

            response = client.post("/v1/cts/demo/cloud-extract", files=_fake_tiff_file())

        assert response.status_code == 200
        sent_url = create_mock.call_args.kwargs["messages"][0]["content"][1]["image_url"]["url"]
        # requirement: TIFF is never sent to the cloud model; PNG or JPEG data URL both satisfy it
        assert sent_url.startswith(("data:image/png;base64,", "data:image/jpeg;base64,"))
        assert "tiff" not in sent_url[:40].lower()


class TestUnreadableFileRejected:
    def test_extract_returns_422_for_unreadable_file(self):
        client = _authed_client()
        with patch(
            "shared.config.config_service.config_service.get_secret",
            new=AsyncMock(return_value="hf_fake_token"),
        ):
            response = client.post("/v1/cts/demo/cloud-extract", files=_fake_unreadable_file())
        assert response.status_code == 422


class TestPreviewEndpoint:
    def test_requires_auth(self):
        app = _make_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.post("/v1/cts/demo/cloud-extract/preview", files=_fake_image_file())
        assert response.status_code == 401

    def test_converts_png_upload_to_png(self):
        client = _authed_client()
        response = client.post("/v1/cts/demo/cloud-extract/preview", files=_fake_image_file())
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        decoded = Image.open(io.BytesIO(response.content))
        assert decoded.format == "PNG"
        decoded.load()

    def test_converts_tiff_upload_to_browser_renderable_png(self):
        """The exact regression this endpoint exists to fix: a TIFF scan
        (common for CTS-2010 archival cheque images) came back as PNG bytes
        that any browser can render in <img>, instead of the original TIFF
        that every mainstream browser fails to decode client-side."""
        client = _authed_client()
        response = client.post("/v1/cts/demo/cloud-extract/preview", files=_fake_tiff_file())
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        decoded = Image.open(io.BytesIO(response.content))
        assert decoded.format == "PNG"
        decoded.load()

    def test_returns_422_for_unreadable_file(self):
        client = _authed_client()
        response = client.post("/v1/cts/demo/cloud-extract/preview", files=_fake_unreadable_file())
        assert response.status_code == 422


def _mock_ocr_httpx_client(text: str):
    """httpx.AsyncClient mock for the boilerplate-strip OCR call: POST /ocr
    returns {"text": ...} the way the local IndicOCR/PaddleOCR service does."""
    post_resp = MagicMock()
    post_resp.raise_for_status = MagicMock()
    post_resp.json = MagicMock(return_value={"text": text})

    client = AsyncMock()
    client.post = AsyncMock(return_value=post_resp)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    return MagicMock(return_value=client)


class TestStripBoilerplateTextViaOCR:
    """Unit tests for _strip_boilerplate_text_via_ocr — the second-pass
    cleanup that reads the bottom strip of a signature crop via local
    PaddleOCR and whites it out if it matches known printed boilerplate
    ("AUTHORISED SIGNATORIES", "PLEASE SIGN ABOVE", etc). See the router's
    own docstring for why this exists: pure blob-shape analysis lets a
    bold multi-word caption slip through as one large connected component."""

    def _crop(self, w: int = 200, h: int = 100) -> Image.Image:
        return Image.new("RGB", (w, h), "white")

    @pytest.mark.asyncio
    async def test_whites_out_bottom_strip_when_boilerplate_detected(self):
        from apps.api.routers.demo_cloud_extract import _strip_boilerplate_text_via_ocr

        crop = self._crop()
        with patch("httpx.AsyncClient", new=_mock_ocr_httpx_client("AUTHORISED SIGNATORIES")), \
             patch(
                 "apps.api.routers.demo_cloud_extract._resolve_indic_ocr_url",
                 new=AsyncMock(return_value="http://indic-ocr:8021"),
             ):
            result = await _strip_boilerplate_text_via_ocr(crop, "test-bank")

        # Bottom ~40% strip must now be pure white (255,255,255).
        cw, ch = result.size
        strip_top = int(ch * 0.60)
        sample = result.crop((0, strip_top, cw, ch)).getcolors()
        assert sample == [(sample[0][0], (255, 255, 255))]

    @pytest.mark.asyncio
    async def test_leaves_crop_untouched_when_no_boilerplate_keyword_matches(self):
        from apps.api.routers.demo_cloud_extract import _strip_boilerplate_text_via_ocr

        crop = self._crop()
        with patch("httpx.AsyncClient", new=_mock_ocr_httpx_client("SOME RANDOM TEXT")), \
             patch(
                 "apps.api.routers.demo_cloud_extract._resolve_indic_ocr_url",
                 new=AsyncMock(return_value="http://indic-ocr:8021"),
             ):
            result = await _strip_boilerplate_text_via_ocr(crop, "test-bank")

        assert list(result.getdata()) == list(crop.getdata())

    @pytest.mark.asyncio
    async def test_leaves_crop_untouched_when_ocr_returns_empty_text(self):
        from apps.api.routers.demo_cloud_extract import _strip_boilerplate_text_via_ocr

        crop = self._crop()
        with patch("httpx.AsyncClient", new=_mock_ocr_httpx_client("")), \
             patch(
                 "apps.api.routers.demo_cloud_extract._resolve_indic_ocr_url",
                 new=AsyncMock(return_value="http://indic-ocr:8021"),
             ):
            result = await _strip_boilerplate_text_via_ocr(crop, "test-bank")

        assert list(result.getdata()) == list(crop.getdata())

    @pytest.mark.asyncio
    async def test_degrades_gracefully_when_ocr_service_unreachable(self):
        """Best-effort by design: OCR service down must never break the
        signature crop pipeline — the crop passes through unmodified."""
        from apps.api.routers.demo_cloud_extract import _strip_boilerplate_text_via_ocr

        crop = self._crop()
        with patch("httpx.AsyncClient", side_effect=Exception("connection refused")), \
             patch(
                 "apps.api.routers.demo_cloud_extract._resolve_indic_ocr_url",
                 new=AsyncMock(return_value="http://indic-ocr:8021"),
             ):
            result = await _strip_boilerplate_text_via_ocr(crop, "test-bank")

        assert list(result.getdata()) == list(crop.getdata())

    @pytest.mark.asyncio
    async def test_skips_ocr_entirely_for_too_small_crop(self):
        """Crops under 20px tall can't contain a meaningful caption strip --
        must return untouched without ever calling the OCR service."""
        from apps.api.routers.demo_cloud_extract import _strip_boilerplate_text_via_ocr

        crop = self._crop(w=200, h=15)
        mock_client_factory = _mock_ocr_httpx_client("AUTHORISED SIGNATORIES")
        with patch("httpx.AsyncClient", new=mock_client_factory), \
             patch(
                 "apps.api.routers.demo_cloud_extract._resolve_indic_ocr_url",
                 new=AsyncMock(return_value="http://indic-ocr:8021"),
             ):
            result = await _strip_boilerplate_text_via_ocr(crop, "test-bank")

        mock_client_factory.assert_not_called()
        assert list(result.getdata()) == list(crop.getdata())

    @pytest.mark.asyncio
    async def test_keyword_match_is_case_insensitive_on_ocr_output(self):
        """OCR text is upper-cased before matching -- a lowercase/mixed-case
        read of the boilerplate must still trigger the whiteout."""
        from apps.api.routers.demo_cloud_extract import _strip_boilerplate_text_via_ocr

        crop = self._crop()
        with patch("httpx.AsyncClient", new=_mock_ocr_httpx_client("please sign above")), \
             patch(
                 "apps.api.routers.demo_cloud_extract._resolve_indic_ocr_url",
                 new=AsyncMock(return_value="http://indic-ocr:8021"),
             ):
            result = await _strip_boilerplate_text_via_ocr(crop, "test-bank")

        cw, ch = result.size
        strip_top = int(ch * 0.60)
        sample = result.crop((0, strip_top, cw, ch)).getcolors()
        assert sample == [(sample[0][0], (255, 255, 255))]


class TestRerouteIndicTextFieldsTriggersOnNull:
    """Regression tests for the real bug fixed 2026-09-17: the reroute to
    local IndicOCR only fired when the cloud VLM's own output already
    contained visible Indic-script characters. Once the anti-hallucination
    prompt fix (same session) made the VLM return null instead of guessing
    for illegible handwriting, that trigger condition would never fire
    again -- there's no script to detect in a null. The fix adds
    "field is empty/'null'" as a second trigger condition alongside the
    original "detected Indic script" one."""

    @pytest.mark.asyncio
    async def test_reroute_fires_when_field_is_none_not_just_when_indic_script_detected(self):
        from apps.api.routers.demo_cloud_extract import _reroute_indic_text_fields

        parsed = {"payee_name": None, "amount_words": "three thousand only"}
        img = Image.new("RGB", (400, 200), "white")

        with patch(
            "apps.api.routers.demo_cloud_extract._call_indic_ocr_single_crop",
            new=AsyncMock(return_value=(None, None)),
        ), patch(
            "apps.api.routers.demo_cloud_extract._call_indic_ocr_zones",
            new=AsyncMock(return_value=({"payee_name": "ಕೈಲಾಸ", "script": "kannada", "backend": "paddle"}, True, None)),
        ) as mock_zones:
            updated, rerouted, error = await _reroute_indic_text_fields(parsed, img, "test-bank")

        mock_zones.assert_called_once()
        assert rerouted is not None and "payee_name" in rerouted
        assert updated["payee_name"] == "ಕೈಲಾಸ"

    @pytest.mark.asyncio
    async def test_reroute_still_fires_on_detected_indic_script_original_condition(self):
        """The original trigger condition (VLM hallucinated visible Indic
        text) must keep working -- this fix only adds a second condition,
        never removes the first."""
        from apps.api.routers.demo_cloud_extract import _reroute_indic_text_fields

        parsed = {"payee_name": "अभिलाष", "amount_words": "ten thousand only"}
        img = Image.new("RGB", (400, 200), "white")

        with patch(
            "apps.api.routers.demo_cloud_extract._call_indic_ocr_single_crop",
            new=AsyncMock(return_value=(None, None)),
        ), patch(
            "apps.api.routers.demo_cloud_extract._call_indic_ocr_zones",
            new=AsyncMock(return_value=({"payee_name": "अभिलाष रेड्डी", "script": "devanagari", "backend": "paddle"}, True, None)),
        ) as mock_zones:
            updated, rerouted, error = await _reroute_indic_text_fields(parsed, img, "test-bank")

        mock_zones.assert_called_once()
        assert rerouted is not None and "payee_name" in rerouted

    @pytest.mark.asyncio
    async def test_no_reroute_when_all_fields_present_and_latin(self):
        """Common case (English cheque) must never call the IndicOCR
        service at all -- no wasted local OCR calls."""
        from apps.api.routers.demo_cloud_extract import _reroute_indic_text_fields

        parsed = {"payee_name": "JAGADISH.V", "amount_words": "Fourteen lakh only"}
        img = Image.new("RGB", (400, 200), "white")

        with patch(
            "apps.api.routers.demo_cloud_extract._call_indic_ocr_zones",
            new=AsyncMock(),
        ) as mock_zones:
            updated, rerouted, error = await _reroute_indic_text_fields(parsed, img, "test-bank")

        mock_zones.assert_not_called()
        assert rerouted is None
        assert updated == parsed


class TestCloudModelUsesLocalSignatureDetector:
    """The cloud model reads the fields; the signature is located and cleaned locally (same as Sig Batch Test)."""

    _EXTRACTION = {"payee_name": "Test Payee", "signature_present": True, "signature_bboxes": [[0.1, 0.1, 0.4, 0.4]]}

    def _post(self, detector_result):
        from PIL import ImageDraw
        img = Image.new("RGB", (400, 200), "white")
        d = ImageDraw.Draw(img)
        for k in range(6):
            d.line((250 + k * 12, 130, 262 + k * 12, 165, 274 + k * 12, 135), fill="black", width=3)
        buf = io.BytesIO()
        img.save(buf, format="PNG")

        async def _no_strip(crop, bank_id):
            return crop

        mod = "apps.api.routers.demo_cloud_extract"
        with patch("shared.config.config_service.config_service.get_secret", new=AsyncMock(return_value="hf_fake_token")), \
             patch("openai.AsyncOpenAI") as cls, \
             patch(f"{mod}._call_sig_detector", new=AsyncMock(return_value=detector_result)) as detector, \
             patch(f"{mod}._strip_boilerplate_text_via_ocr", new=_no_strip):
            inst = AsyncMock()
            inst.chat.completions.create = AsyncMock(return_value=_mock_hf_response(json.dumps(self._EXTRACTION)))
            cls.return_value = inst
            r = _authed_client().post("/v1/cts/demo/cloud-extract", params={"model": "qwen-72b"},
                                      files={"file": ("c.png", io.BytesIO(buf.getvalue()), "image/png")})
        assert r.status_code == 200
        return r.json(), detector

    def test_crop_comes_from_the_detector_box(self):
        body, detector = self._post(([{"bbox": [0.6, 0.6, 0.85, 0.85]}], True))
        detector.assert_awaited_once()
        assert len(body["signature_crops"]) == 1
        assert body["signature_bboxes"] == [[0.6, 0.6, 0.85, 0.85]]
        assert body["signature_count"] == 1
        assert not body["signature_crops_estimated"]

    def test_detector_offline_falls_back_to_the_model_box_and_says_estimated(self):
        body, _ = self._post(([], False))
        assert len(body["signature_crops"]) == 1
        assert body["signature_crops_estimated"] is True

    def test_detector_finds_nothing_so_no_crop_is_guessed(self):
        body, _ = self._post(([], True))
        assert body["signature_crops"] is None
        assert body["signature_bboxes"] is None
        assert body["signature_present"] is True
