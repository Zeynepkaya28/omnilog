from __future__ import annotations

from pathlib import Path

import pytest

from omnilog.config import ConfigError, load_config, load_config_text

ROOT = Path(__file__).resolve().parents[2]
ENV = {
    "SLACK_WEBHOOK_URL": "https://hooks.slack.test/x",
    "SMTP_HOST": "smtp.test",
    "ALERT_WEBHOOK_URL": "https://hook.test/a",
    "WEBHOOK_SECRET": "s3cret",
}


def test_example_config_loads_with_env() -> None:
    cfg = load_config(ROOT / "config.example.yaml", env=ENV)
    assert [s.id for s in cfg.sources] == ["payment-api", "legacy-billing", "edge-routers"]
    assert cfg.sources[1].parser_options == {"csv_columns": ["timestamp", "level", "service", "message"]}
    assert cfg.alerts.channels["slack"]["webhook_url"] == ENV["SLACK_WEBHOOK_URL"]
    assert cfg.alerts.channels["webhook"]["secret"] == "s3cret"
    assert [list(s)[0] for s in cfg.pipeline] == ["filter", "mask", "enrich", "anomaly"]
    assert cfg.alerts.routes[0].channels == ["slack", "email"]


@pytest.mark.parametrize("name", ["docker/config.yaml", "docker/demo.yaml"])
def test_shipped_docker_configs_load(name: str) -> None:
    # Render/compose demoları bu dosyalarla açılır; şema değişince sessizce bozulmasınlar.
    cfg = load_config(ROOT / name, env=ENV)
    assert cfg.ui.enabled and [s.id for s in cfg.sources] == ["payment-api", "legacy-billing", "edge-routers"]


def test_missing_env_is_reported() -> None:
    with pytest.raises(ConfigError, match="SLACK_WEBHOOK_URL"):
        load_config(ROOT / "config.example.yaml", env={k: v for k, v in ENV.items() if k != "SLACK_WEBHOOK_URL"})


def test_env_default_and_inline_substitution() -> None:
    cfg = load_config_text(
        "alerts:\n  channels:\n    webhook: { url: 'https://${HOST:-h.test}/x', secret: ${S:-} }\n", env={}
    )
    assert cfg.alerts.channels["webhook"] == {"url": "https://h.test/x", "secret": ""}


def test_env_values_are_not_yaml_parsed() -> None:
    cfg = load_config_text("alerts:\n  channels:\n    x: { url: ${U}, secret: ${S} }\n", env={"U": "a: [b", "S": "{x}"})
    assert cfg.alerts.channels["x"]["url"] == "a: [b"


@pytest.mark.parametrize(
    "text",
    [
        "alerts:\n  channels:\n    webhook: { url: http://x, secret: plaintext }\n",
        "alerts:\n  channels:\n    slack: { webhook_url: https://hooks.slack.com/abc }\n",
        "alerts:\n  channels:\n    email: { smtp_host: h, password: 'p-${X}' }\n",
    ],
)
def test_plaintext_secrets_rejected(text: str) -> None:
    with pytest.raises(ConfigError, match="gizli bir alandır"):
        load_config_text(text, env={"X": "1"})


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("- a\n- b\n", "kökü"),
        ("sources: [\n", "YAML"),
        ("pipeline:\n  - { filter: {}, mask: {} }\n", "bir anahtar"),
        ("pipeline:\n  - filter: 3\n", "sözlük"),
        ("sources:\n  - { id: a }\n  - { id: a }\n", "tekrarlanan"),
        ("sources:\n  - { id: 'bad id!' }\n", "geçersiz kaynak"),
        ("alerts:\n  routes:\n    - { severity: CRITICAL, channels: [pager] }\n", "tanımsız kanal"),
        ("alerts:\n  retry: { max_attempts: 9 }\n", "max_attempts"),
        ("unknown_key: 1\n", "unknown_key"),
    ],
)
def test_invalid_configs(text: str, match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        load_config_text(text, env={})


def test_empty_config_uses_defaults(tmp_path: Path) -> None:
    p = tmp_path / "c.yaml"
    p.write_text("", encoding="utf-8")
    cfg = load_config(p)
    assert [list(s)[0] for s in cfg.pipeline] == ["filter", "mask", "enrich", "anomaly"]
    assert cfg.ingest.queue_size == 10_000 and cfg.engine.failure_mode == "fail_open"
    with pytest.raises(ConfigError, match="okunamadı"):
        load_config(tmp_path / "missing.yaml")
