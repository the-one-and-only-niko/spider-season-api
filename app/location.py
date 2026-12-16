import math
from typing import Tuple


EARTH_RADIUS_KM = 6371.0088
GENERALIZATION_GRID_KM = 25.0
KM_PER_LATITUDE_DEGREE = 111.32


def generalize_coordinates(latitude: float, longitude: float) -> Tuple[float, float]:
    """Snap a location to an approximately 25 km grid before sending it upstream."""
    latitude_step = GENERALIZATION_GRID_KM / KM_PER_LATITUDE_DEGREE
    coarse_latitude = round(latitude / latitude_step) * latitude_step
    cosine = abs(math.cos(math.radians(coarse_latitude)))
    if cosine < 1e-6:
        coarse_longitude = 0.0
    else:
        longitude_step = GENERALIZATION_GRID_KM / (KM_PER_LATITUDE_DEGREE * cosine)
        coarse_longitude = round(longitude / longitude_step) * longitude_step
        coarse_longitude = ((coarse_longitude + 180.0) % 360.0) - 180.0
    return coarse_latitude, coarse_longitude


def _destination(latitude: float, longitude: float, distance_km: float, bearing: float):
    angular_distance = distance_km / EARTH_RADIUS_KM
    lat1 = math.radians(latitude)
    lon1 = math.radians(longitude)
    sin_lat2 = (
        math.sin(lat1) * math.cos(angular_distance)
        + math.cos(lat1) * math.sin(angular_distance) * math.cos(bearing)
    )
    lat2 = math.asin(max(-1.0, min(1.0, sin_lat2)))
    lon2 = lon1 + math.atan2(
        math.sin(bearing) * math.sin(angular_distance) * math.cos(lat1),
        math.cos(angular_distance) - math.sin(lat1) * math.sin(lat2),
    )
    longitude_degrees = ((math.degrees(lon2) + 180.0) % 360.0) - 180.0
    return math.degrees(lat2), longitude_degrees


def _clip_at_longitude(points, boundary, keep_less):
    """Clip a lon/lat ring against a vertical dateline boundary."""
    if not points:
        return []

    def inside(point):
        return point[0] <= boundary if keep_less else point[0] >= boundary

    clipped = []
    previous = points[-1]
    previous_inside = inside(previous)
    for current in points:
        current_inside = inside(current)
        if current_inside != previous_inside:
            delta_lon = current[0] - previous[0]
            if delta_lon:
                ratio = (boundary - previous[0]) / delta_lon
                latitude = previous[1] + ratio * (current[1] - previous[1])
                clipped.append((boundary, latitude))
        if current_inside:
            clipped.append(current)
        previous = current
        previous_inside = current_inside
    return clipped


def _ring_text(points, longitude_shift=0.0):
    ring = [
        "{:.5f} {:.5f}".format(longitude + longitude_shift, latitude)
        for longitude, latitude in points
    ]
    if ring and ring[0] != ring[-1]:
        ring.append(ring[0])
    return ",".join(ring)


def build_search_geometry(latitude: float, longitude: float, radius_km: float) -> str:
    """Create a generalized eight-sided WKT search circle for GBIF."""
    center_latitude, center_longitude = generalize_coordinates(latitude, longitude)
    points = []
    for index in range(8):
        bearing = 2.0 * math.pi * index / 8.0
        point_latitude, point_longitude = _destination(
            center_latitude, center_longitude, radius_km, bearing
        )
        longitude_delta = ((point_longitude - center_longitude + 180.0) % 360.0) - 180.0
        points.append((center_longitude + longitude_delta, point_latitude))

    minimum_longitude = min(point[0] for point in points)
    maximum_longitude = max(point[0] for point in points)
    if maximum_longitude > 180.0:
        main_side = _clip_at_longitude(points, 180.0, keep_less=True)
        wrapped_side = _clip_at_longitude(points, 180.0, keep_less=False)
        return "MULTIPOLYGON((({})),(({})))".format(
            _ring_text(main_side), _ring_text(wrapped_side, longitude_shift=-360.0)
        )
    if minimum_longitude < -180.0:
        main_side = _clip_at_longitude(points, -180.0, keep_less=False)
        wrapped_side = _clip_at_longitude(points, -180.0, keep_less=True)
        return "MULTIPOLYGON((({})),(({})))".format(
            _ring_text(main_side), _ring_text(wrapped_side, longitude_shift=360.0)
        )
    return "POLYGON(({}))".format(_ring_text(points + [points[0]]))
