"""Anomali dedektörleri (Strategy)."""

from omnilog.anomaly.base import DETECTORS, KeyedState, register_detector
from omnilog.anomaly.rate_spike import RateSpikeDetector
from omnilog.anomaly.threshold import ThresholdDetector

__all__ = ["DETECTORS", "KeyedState", "RateSpikeDetector", "ThresholdDetector", "register_detector"]
