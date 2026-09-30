# Evolved by JARVIS on 2026-09-30 20:53 for: tell me the weather in pune
import json
import re

SKILL = {'name': 'weather_fetch', 'description': 'Retrieve current weather information for a specified location.', 'triggers': ['\\bweather\\b[^\\n]*\\b(in|for)\\b'], 'version': 1, 'origin': 'evolved'}


def _extract_location(request: str) -> str:
    """
    Extract the location mentioned after the words 'weather', 'in' or 'for'.
    """
    m = re.search(r"\bweather\b.*?\b(?:in|for)\b\s+([A-Za-z\s,]+)", request, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    # Fallback: last word(s) after the keyword
    parts = re.split(r"\b(?:in|for)\b", request, flags=re.IGNORECASE)
    if len(parts) > 1:
        return parts[-1].strip()
    return ""


def run(request, context):
    location = _extract_location(request)
    if not location:
        return "Please tell me which location you want the weather for."

    # Encode spaces for URL without importing urllib
    encoded_location = re.sub(r"\s+", "%20", location.strip())
    url = f"https://wttr.in/{encoded_location}?format=j1"

    response_text = context["actions"].http_request(url)
    if not response_text:
        return f"Couldn't retrieve weather data for {location}."

    # Guard against verification placeholder "{}"
    if response_text.strip() == "{}":
        return f"Weather data for {location} is currently unavailable."

    data = json.loads(response_text)

    current = data.get("current_condition", [{}])[0]
    temp_c = current.get("temp_C")
    weather_desc = current.get("weatherDesc", [{}])[0].get("value", "")
    humidity = current.get("humidity")
    wind_kph = current.get("windspeedKmph")

    parts = [f"Weather in {location.title()}:"]
    if temp_c is not None:
        parts.append(f"Temperature: {temp_c}°C")
    if weather_desc:
        parts.append(f"Condition: {weather_desc}")
    if humidity:
        parts.append(f"Humidity: {humidity}%")
    if wind_kph:
        parts.append(f"Wind: {wind_kph} km/h")

    return " | ".join(parts)
