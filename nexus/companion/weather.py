"""Weather from Open-Meteo (no account, no key). Sends the place name for
geocoding and its coordinates for the forecast; nothing else."""

from __future__ import annotations

import time

import httpx

WMO = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
    82: "violent showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms",
    96: "thunderstorms with hail", 99: "thunderstorms with hail",
}

_cache: dict[tuple, tuple[float, dict]] = {}


class WeatherError(RuntimeError):
    pass


async def geocode(place: str, client: httpx.AsyncClient) -> dict:
    r = await client.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": place, "count": 1, "language": "en"})
    r.raise_for_status()
    results = r.json().get("results") or []
    if not results:
        raise WeatherError(f"I couldn't find a place called {place!r}")
    g = results[0]
    return {"name": g["name"], "country": g.get("country", ""), "lat": g["latitude"], "lon": g["longitude"], "tz": g.get("timezone", "auto")}


async def forecast(place: str, unit: str = "celsius", *, timeout: float = 8.0) -> dict:
    key = (place.casefold(), unit)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < 900:
        return hit[1]
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            g = await geocode(place, client)
            r = await client.get("https://api.open-meteo.com/v1/forecast", params={
                "latitude": g["lat"], "longitude": g["lon"], "timezone": g["tz"], "temperature_unit": unit,
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunset",
                "forecast_days": 2,
            })
            r.raise_for_status()
            d = r.json()
    except httpx.HTTPError as exc:
        raise WeatherError(f"weather service unreachable ({exc.__class__.__name__})") from exc
    sym = "°F" if unit == "fahrenheit" else "°C"
    cur, daily = d["current"], d["daily"]

    def day(i: int) -> dict:
        return {"summary": WMO.get(daily["weather_code"][i], "mixed"), "high": f"{round(daily['temperature_2m_max'][i])}{sym}",
                "low": f"{round(daily['temperature_2m_min'][i])}{sym}", "rain_chance": f"{daily['precipitation_probability_max'][i] or 0}%",
                "sunset": str(daily["sunset"][i])[-5:]}

    out = {
        "place": f"{g['name']}, {g['country']}".strip(", "),
        "now": {"summary": WMO.get(cur["weather_code"], "mixed"), "temperature": f"{round(cur['temperature_2m'])}{sym}",
                "feels_like": f"{round(cur['apparent_temperature'])}{sym}", "humidity": f"{cur['relative_humidity_2m']}%",
                "wind_kmh": round(cur["wind_speed_10m"])},
        "today": day(0), "tomorrow": day(1),
    }
    _cache[key] = (time.time(), out)
    return out
