"""tools.py — the tool the models can call. In a real app it would call your own weather
service; here it returns canned data so the example is deterministic and self-contained."""

DESCRIPTION = "Get the current weather for a city."
CITY_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"city": {"type": "string", "description": "City name, e.g. 'Paris'"}},
    "required": ["city"],
}

TEMPERATURES_C = {
    "paris": 18,
    "lisbon": 24,
    "london": 14,
    "madrid": 27,
}


def get_weather(city: str) -> dict[str, object]:
    return {
        "city": city,
        # "Lisbon, Portugal" -> "lisbon"; unknown cities get a default.
        "temperatureC": TEMPERATURES_C.get(city.split(",")[0].strip().lower(), 20),
        "condition": "sunny",
    }
