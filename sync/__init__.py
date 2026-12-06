"""Temporal-consistency module for live cameras: frame-selection policies and timestamp overlay."""

from .policies import SyncPolicy, LatestPolicy, PlayoutPolicy, make_policy  # noqa: F401
