"""The cloud demo's model routes must name a provider that serves the model (checked live 2026-12-03), and the API and the
worker fallback must agree. Providers drop models without notice; re-check with a synthetic image before a demo."""
from apps.api.routers import demo_cloud_extract
from shared.ai import hf_cloud_fallback

QWEN_72B = "Qwen/Qwen2.5-VL-72B-Instruct:parasail"
SECOND_READER = "Qwen/Qwen3-VL-30B-A3B-Instruct:deepinfra"
GEMMA = "google/gemma-3-27b-it:deepinfra"


def test_api_routes():
    assert demo_cloud_extract._MODEL_MAPPING == {"qwen-32b": SECOND_READER, "qwen-72b": QWEN_72B, "gemma-27b": GEMMA}


def test_worker_fallback_routes():
    assert hf_cloud_fallback._MODEL_MAPPING == {"qwen-72b": QWEN_72B, "qwen3-vl-32b": SECOND_READER}


def test_second_reader_is_not_the_first_reader():
    m = hf_cloud_fallback._MODEL_MAPPING
    assert m["qwen3-vl-32b"].split(":")[0] != m["qwen-72b"].split(":")[0]
