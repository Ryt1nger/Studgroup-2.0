from studgroup_api.domain.health import ReadinessProbe


def ensure_ready(probe: ReadinessProbe) -> None:
    probe.check()
