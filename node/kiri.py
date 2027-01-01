"""Backwards-compatible Kiri client. The default never falls back to Docker."""

from .engine import Engine, EngineError, data_folder, limits

__all__ = ["Kiri", "EngineError", "data_folder", "limits"]


class Kiri(Engine):
    def __init__(self, socket="/run/kiri/docker.sock"):
        super().__init__("kiri", socket)
