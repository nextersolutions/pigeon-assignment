"""Seeded timer/club simulator and independent oracle (never imports pigeon.domain)."""

from .scenario import DEFAULT_SEED, Season, build_season

__all__ = ["DEFAULT_SEED", "Season", "build_season"]
