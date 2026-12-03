"""Optional weather text for the RJ (Open-Meteo, no API key). Failures just mean 'no weather'."""
from __future__ import annotations

import json
import logging
import time
import urllib.request

log = logging.getLogger("weather")
WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy",
       51: "drizzly", 53: "drizzly", 55: "drizzly", 61: "rainy", 63: "rainy", 65: "pouring rain",
       80: "showery", 81: "showery", 82: "very showery", 95: "stormy", 96: "stormy", 99: "stormy"}


def parse_open_meteo(data: dict) -> str | None:
    try:
        cur = data["current"]
        return f"{round(cur['temperature_2m'])} degrees and {WMO.get(int(cur['weather_code']), 'mixed')}"
    except (KeyError, TypeError, ValueError):
        return None


def parse_open_meteo_info(data: dict) -> dict | None:
    """Structured weather for the context builder (ENG-025/055): temp_c, condition, rain_chance."""
    try:
        cur = data["current"]
        info = {"temp_c": round(float(cur["temperature_2m"])), "condition": WMO.get(int(cur["weather_code"]), "mixed")}
    except (KeyError, TypeError, ValueError):
        return None
    try:
        info["rain_chance"] = int(data["hourly"]["precipitation_probability"][0])
    except (KeyError, TypeError, ValueError, IndexError):
        info["rain_chance"] = None
    return info


class Weather:
    def __init__(self, lat: str = "", lon: str = "", static: str = "", ttl: int = 900):
        self.lat, self.lon, self.static, self.ttl = lat, lon, static, ttl
        self._val, self._info, self._at = None, None, 0.0

    def _refresh(self) -> None:
        if time.time() - self._at < self.ttl:
            return
        url = (f"https://api.open-meteo.com/v1/forecast?latitude={self.lat}&longitude={self.lon}"
               "&current=temperature_2m,weather_code&hourly=precipitation_probability&forecast_hours=1")
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                data = json.load(r)
            self._val, self._info = parse_open_meteo(data), parse_open_meteo_info(data)
        except Exception as e:
            log.warning("weather fetch failed: %s", e)
        self._at = time.time()          # don't hammer the API when it fails

    def get(self) -> str | None:
        if self.static:
            return self.static
        if not (self.lat and self.lon):
            return None
        self._refresh()
        return self._val

    def get_info(self) -> dict | None:
        if self.static or not (self.lat and self.lon):
            return None
        self._refresh()
        return self._info
