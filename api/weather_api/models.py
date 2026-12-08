"""The one response shape the UI reads. If an upstream payload changes, a test fails here first."""

from pydantic import BaseModel


class Location(BaseModel):
    query: str
    name: str
    state: str | None
    lat: float
    lon: float
    time_zone: str
    grid: str  # weather.gov office and grid cell, e.g. "BOI/133,86"


class Current(BaseModel):
    observed_at: str | None
    station: str
    station_name: str
    conditions: str | None
    temp_f: int | None
    temp_c: int | None
    feels_like_f: int | None  # wind chill or heat index when either applies
    feels_like_c: int | None
    humidity_pct: int | None
    dewpoint_f: int | None
    dewpoint_c: int | None
    wind_mph: int | None
    wind_kmh: int | None
    wind_dir: str | None


class Hour(BaseModel):
    start: str
    is_day: bool
    temp_f: int | None
    temp_c: int | None
    precip_pct: int | None
    humidity_pct: int | None
    wind_mph: int | None
    wind_dir: str | None
    short: str


class ModelHour(BaseModel):
    start: str
    temp_f: int | None
    temp_c: int | None


class ModelForecast(BaseModel):
    name: str
    station: str  # the forecast is for this airport station, not the exact searched point
    issued: str  # the observation hour the forecast starts from
    hours: list[ModelHour]


class Weather(BaseModel):
    location: Location
    current: Current
    hourly: list[Hour]
    model: ModelForecast | None = None  # None when the model or 24 h of observations is unavailable
    cached: bool
    source: str = "National Weather Service (api.weather.gov); geocoding by OpenStreetMap Nominatim"
