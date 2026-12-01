class PlannerError(Exception):
    """Base class for errors surfaced to API clients."""

    status_code = 400


class LocationError(PlannerError):
    status_code = 400


class NoRouteError(PlannerError):
    status_code = 422


class InfeasibleRouteError(PlannerError):
    """No sequence of stations keeps every gap within the vehicle's range."""

    status_code = 422


class UpstreamError(PlannerError):
    status_code = 502
