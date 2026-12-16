from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class LocationQuery(BaseModel):
    """A city name or a caller-provided coordinate pair for one read-only query."""

    model_config = ConfigDict(extra="forbid")

    place: Optional[str] = Field(default=None, max_length=150)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    radius_km: float = Field(default=25, ge=18, le=50)
    location_source: Literal["coordinates", "gps"] = "coordinates"
    gps_consent: bool = False

    @field_validator("place")
    @classmethod
    def normalize_place(cls, value):
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("place must not be blank")
        return value

    @model_validator(mode="after")
    def require_one_location(self):
        has_place = self.place is not None
        has_any_coordinate = self.latitude is not None or self.longitude is not None
        has_coordinate_pair = self.latitude is not None and self.longitude is not None
        if has_place == has_any_coordinate:
            raise ValueError("provide either place or both coordinates")
        if has_any_coordinate and not has_coordinate_pair:
            raise ValueError("latitude and longitude must be provided together")
        if has_place and (self.location_source == "gps" or self.gps_consent):
            raise ValueError("GPS consent flags require a coordinate pair")
        if self.location_source == "gps" and not self.gps_consent:
            raise ValueError("GPS coordinates require explicit consent")
        if self.location_source == "coordinates" and self.gps_consent:
            raise ValueError("gps_consent is only valid when location_source is gps")
        return self
