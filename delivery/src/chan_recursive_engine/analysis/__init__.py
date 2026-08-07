from __future__ import annotations

from .models import AnalysisResult, LayerArtifacts, SignalArtifacts

__all__ = [
    "AnalysisResult",
    "LayerArtifacts",
    "SignalArtifacts",
    "run_symbol_analysis",
]


def __getattr__(name: str):
    if name == "run_symbol_analysis":
        from .runner import run_symbol_analysis

        return run_symbol_analysis
    raise AttributeError(name)
