"""V71 R4F production adapter for the MT5 launch profile."""


class R4FBlocked(RuntimeError):
    """No legal continuation yet at the current, confirmed read frontier."""

    failure_class = "market_frontier_blocked"
