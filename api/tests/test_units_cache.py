from weather_api import units as U
from weather_api.cache import TTLCache


def test_temperature_round_trip():
    assert U.c_to_f(0) == 32
    assert U.c_to_f(100) == 212
    assert round(U.f_to_c(212)) == 100
    assert U.c_to_f(None) is None


def test_speed_units():
    assert round(U.speed_to_mph(27.792, "wmoUnit:km_h-1")) == 17
    assert round(U.speed_to_mph(10, "wmoUnit:m_s-1")) == 22
    assert U.speed_to_mph(5, "wmoUnit:furlong") is None  # unknown unit is None, never a wrong number
    assert U.speed_to_mph(None, "wmoUnit:km_h-1") is None


def test_temp_to_c_by_unit_code():
    assert U.temp_to_c(7, "wmoUnit:degC") == 7
    assert round(U.temp_to_c(50, "wmoUnit:degF")) == 10
    assert U.temp_to_c(7, "wmoUnit:kelvin") is None


def test_parse_mph_takes_upper_bound():
    assert U.parse_mph("10 mph") == 10
    assert U.parse_mph("5 to 15 mph") == 15
    assert U.parse_mph("") is None


def test_compass():
    assert U.degrees_to_compass(0) == "N"
    assert U.degrees_to_compass(310) == "NW"
    assert U.degrees_to_compass(359) == "N"
    assert U.degrees_to_compass(None) is None


def test_cache_expires(clock):
    c = TTLCache(clock=clock)
    c.set("a", 1, ttl=10)
    assert c.get("a") == 1
    clock.t += 10
    assert c.get("a") is None


def test_cache_evicts_least_recently_used(clock):
    c = TTLCache(max_items=2, clock=clock)
    c.set("a", 1, 60)
    c.set("b", 2, 60)
    c.get("a")  # a is now the most recent
    c.set("c", 3, 60)  # evicts b
    assert c.get("b") is None and c.get("a") == 1 and c.get("c") == 3
