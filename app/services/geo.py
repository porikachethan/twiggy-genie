from math import asin, cos, radians, sin, sqrt

SPEED_KMH = 20
EARTH_RADIUS_KM = 6371.0

CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.968, 77.5871),
    "Chennai": (13.0689, 80.2747),
    "Delhi": (28.6225, 77.2146),
    "Hyderabad": (17.3892, 78.4804),
    "Mumbai": (19.059, 72.8782),
    "Pune": (18.5116, 73.8745),
}


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    dlat, dlng = radians(lat2 - lat1), radians(lng2 - lng1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, a)))


def eta_minutes(prep_minutes: int, distance_km: float) -> int:
    return round(prep_minutes + distance_km / SPEED_KMH * 60)
