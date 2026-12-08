"""YAML yükleyici: ortam değişkeni ikamesi + gizli değer politikası.

``${VAR}`` referansları YAML ayrıştırılmadan önce güvenli yer tutuculara çevrilir (``{ url: ${X} }``
gibi akış eşlemelerinde süslü parantezler YAML'ı bozmasın ve ortam değerleri YAML olarak
yorumlanmasın diye), ayrıştırmadan sonra gerçek değerlerle değiştirilir.

Gizli alanlar (``secret``, ``password``, ``webhook_url``, ``token``, ``api_key``) düz metin olamaz;
yalnızca tam bir ``${VAR}`` referansı kabul edilir.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from omnilog.config.schema import OmniLogConfig

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_PLACEHOLDER_RE = re.compile(r"__OMNILOG_ENV_(\d+)__")
SECRET_KEYS = frozenset({"secret", "password", "webhook_url", "token", "api_key", "hash_salt"})


class ConfigError(Exception):
    pass


def load_config(path: str | os.PathLike[str], env: Mapping[str, str] | None = None) -> OmniLogConfig:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"yapılandırma okunamadı: {exc}") from exc
    return load_config_text(text, env)


def load_config_text(text: str, env: Mapping[str, str] | None = None) -> OmniLogConfig:
    environ = os.environ if env is None else env
    refs: list[tuple[str, str | None]] = []

    def to_placeholder(match: re.Match[str]) -> str:
        refs.append((match.group(1), match.group(2)))
        return f"__OMNILOG_ENV_{len(refs) - 1}__"

    try:
        tree = yaml.safe_load(_ENV_RE.sub(to_placeholder, text)) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML hatası: {exc}") from exc
    if not isinstance(tree, dict):
        raise ConfigError("yapılandırmanın kökü bir eşleme olmalı")

    missing: list[str] = []
    resolved = _resolve(tree, refs, environ, missing, path="")
    if missing:
        raise ConfigError(f"tanımsız ortam değişkenleri: {', '.join(sorted(set(missing)))}")
    try:
        return OmniLogConfig.model_validate(resolved)
    except ValidationError as exc:
        raise ConfigError(str(exc)) from exc


def _resolve(
    node: Any,
    refs: list[tuple[str, str | None]],
    env: Mapping[str, str],
    missing: list[str],
    path: str,
    key: str | None = None,
) -> Any:
    if isinstance(node, dict):
        return {k: _resolve(v, refs, env, missing, f"{path}.{k}", str(k)) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve(v, refs, env, missing, f"{path}[{i}]") for i, v in enumerate(node)]
    if key is not None and key.lower() in SECRET_KEYS and node is not None:
        if not (isinstance(node, str) and _PLACEHOLDER_RE.fullmatch(node)):
            raise ConfigError(
                f"'{path.lstrip('.')}' gizli bir alandır; düz metin yerine ${{ORTAM_DEGISKENI}} kullanın"
            )
    if isinstance(node, str) and "__OMNILOG_ENV_" in node:

        def substitute(match: re.Match[str]) -> str:
            name, default = refs[int(match.group(1))]
            value = env.get(name)
            if value is None:
                if default is None:
                    missing.append(name)
                    return ""
                return default
            return value

        return _PLACEHOLDER_RE.sub(substitute, node)
    return node
