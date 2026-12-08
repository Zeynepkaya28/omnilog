"""Kanallardan bağımsız uyarı metni yardımcıları."""

from __future__ import annotations

import json

from omnilog.core.models import AnomalyEvent

SEVERITY_EMOJI = {"CRITICAL": ":rotating_light:", "WARNING": ":warning:", "INFO": ":information_source:"}


def title(alert: AnomalyEvent) -> str:
    return f"[{alert.severity.value}] {alert.kind} @ {alert.source}"


def summary_lines(alert: AnomalyEvent) -> list[str]:
    lines = [
        f"Tür: {alert.kind}",
        f"Kaynak: {alert.source}",
        f"Önem: {alert.severity.value}",
        f"Gözlenen: {alert.observed:g} (eşik {alert.threshold:g})",
        f"Aralık: {alert.window_start.isoformat()} → {alert.window_end.isoformat()}",
    ]
    if alert.description:
        lines.append(f"Açıklama: {alert.description}")
    if alert.suppressed_count:
        lines.append(f"Cooldown boyunca susturulan: {alert.suppressed_count}")
    lines.append(f"Anomali id: {alert.id}")
    return lines


def samples_text(alert: AnomalyEvent, limit: int = 2500) -> str:
    rows = [f"{s.get('timestamp', '')} {s.get('level', '')} {s.get('message', '')}" for s in alert.samples]
    text = "\n".join(rows)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def samples_json(alert: AnomalyEvent) -> str:
    return json.dumps(alert.samples, ensure_ascii=False, indent=2, default=str)
