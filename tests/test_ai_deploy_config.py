"""Production runs chat on Haiku 5.5 and plans on Sonnet 5.5; local runs and CI stay on the test
model (#32).

The key reaches production only as a Secret Manager reference: Cloud Run's `--set-secrets` for
the web service and migrate job, and the worker's boot script. Nothing here needs gcloud.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from django.conf import settings

ROOT = Path(settings.BASE_DIR)
HAIKU = "anthropic:claude-haiku-5-5"
SONNET = "anthropic:claude-sonnet-5-5"
SECRET = "callie-anthropic-api-key"


def ai_settings(**env):
    """AI_MODEL, AI_PLAN_MODEL, and AI_TURN_TOKEN_LIMIT from a fresh process with this env."""
    code = (
        "import json, django; django.setup(); from django.conf import settings as s; "
        "print(json.dumps([s.AI_MODEL, s.AI_PLAN_MODEL, s.AI_TURN_TOKEN_LIMIT]))"
    )
    base = {k: v for k, v in os.environ.items() if not k.startswith("AI_")}
    result = subprocess.run(
        [sys.executable, "-c", code],
        env={**base, "DJANGO_SETTINGS_MODULE": "config.settings", **env},
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    return json.loads(result.stdout)


def gcloud_names(**env):
    """The names deploy/gcloud/env.sh defines. It only assigns variables, so sourcing is safe."""
    script = (
        "set -e; source deploy/gcloud/env.sh; "
        'printf "%s\\n" "$ANTHROPIC_KEY_SECRET" "$PROD_AI_MODEL" "$PROD_AI_PLAN_MODEL"'
    )
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PROD_AI_")}
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
        env=clean | env,
    )
    secret, model, plan_model = result.stdout.split()
    return secret, model, plan_model


def test_prod_model_can_be_switched_off_for_one_deploy():
    assert gcloud_names(PROD_AI_MODEL="test")[1] == "test"


def test_settings_take_the_model_from_the_environment():
    assert ai_settings(AI_MODEL=HAIKU, AI_PLAN_MODEL=HAIKU)[:2] == [HAIKU, HAIKU]


def test_plan_model_defaults_to_the_chat_model():
    assert ai_settings(AI_MODEL=HAIKU)[:2] == [HAIKU, HAIKU]


def test_settings_default_to_the_test_model():
    assert ai_settings()[:2] == ["test", "test"]


def test_turn_token_limit_fits_eight_haiku_requests():
    # Each turn request resends about 15k tokens of tools and context (docs/ai.md#limits).
    assert ai_settings()[2] == 150_000


def test_production_chats_on_haiku_and_plans_on_sonnet():
    assert gcloud_names() == (SECRET, HAIKU, SONNET)


def test_plan_model_can_be_overridden_for_one_deploy():
    assert gcloud_names(PROD_AI_PLAN_MODEL=HAIKU)[1:] == (HAIKU, HAIKU)


def test_test_chat_model_turns_plans_off_too():
    assert gcloud_names(PROD_AI_MODEL="test", PROD_AI_PLAN_MODEL=SONNET)[1:] == ("test", "test")


def test_deploy_binds_the_key_by_reference_and_sets_both_models():
    deploy = (ROOT / "scripts/deploy.sh").read_text()
    assert 'secrets="$secrets,ANTHROPIC_API_KEY=$ANTHROPIC_KEY_SECRET:latest"' in deploy
    # The env file Cloud Run gets names models only; the key never appears as a plain value.
    assert 'AI_MODEL: "$PROD_AI_MODEL"' in deploy
    assert 'AI_PLAN_MODEL: "$PROD_AI_PLAN_MODEL"' in deploy
    assert "ANTHROPIC_API_KEY:" not in deploy
    assert 'AI_MODEL: "test"' not in deploy
    # The worker gets both models through metadata, never the key.
    assert "callie-ai-model=$PROD_AI_MODEL,callie-ai-plan-model=$PROD_AI_PLAN_MODEL" in deploy


def test_worker_reads_the_key_from_secret_manager_at_boot():
    init = (ROOT / "deploy/gcloud/worker-cloud-init.yaml").read_text()
    assert f"anthropic_key=$(secret {SECRET} || true)" in init
    assert "md instance/attributes/callie-ai-model" in init
    assert "md instance/attributes/callie-ai-plan-model" in init
    # A VM booted before the plan model existed keeps plans on the chat model.
    assert "ai_plan_model=${ai_plan_model:-$ai_model}" in init
    assert 'if [[ "$ai_model" != test || "$ai_plan_model" != test ]]; then' in init
    for line in (
        "AI_MODEL=$ai_model",
        "AI_PLAN_MODEL=$ai_plan_model",
        "ANTHROPIC_API_KEY=$anthropic_key",
    ):
        assert line in init
    assert "unset secret_key db_password resend_key anthropic_key token" in init


def test_local_and_ci_stay_on_the_test_model():
    assert re.search(r"^AI_MODEL=test$", (ROOT / ".env.example").read_text(), re.M)
    assert "ANTHROPIC_API_KEY" not in (ROOT / ".env.example").read_text()
    assert re.search(r"^\s+AI_MODEL: test$", (ROOT / ".github/workflows/ci.yml").read_text(), re.M)
    assert "-e AI_MODEL=test" in (ROOT / "deploy/smoke-test.sh").read_text()
