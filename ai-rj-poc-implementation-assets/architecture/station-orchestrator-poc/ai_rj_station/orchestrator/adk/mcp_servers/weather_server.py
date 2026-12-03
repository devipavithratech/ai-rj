#!/usr/bin/env python3
"""Weather MCP server — business use case: give the break agent live weather for the time/
weather segment, without hard-coding a weather API call into agent/prompt logic. Swappable:
point WEATHER_LAT/WEATHER_LON at any city, or set WEATHER_TEXT for a fixed value in tests.

Run standalone for testing: python3 weather_server.py
"""
import os
import warnings

warnings.filterwarnings("ignore")

from _common import MCPServer, run_stdio  # noqa: E402

from weather import Weather  # noqa: E402

mcp = MCPServer("ai-rj-weather")
_weather = Weather(os.environ.get("WEATHER_LAT", ""), os.environ.get("WEATHER_LON", ""),
                   os.environ.get("WEATHER_TEXT", ""))


@mcp.tool()
def get_weather() -> dict:
    """Get the current weather text for the station's configured location, if available."""
    text = _weather.get()
    return {"weather": text, "available": text is not None}


if __name__ == "__main__":
    run_stdio(mcp)
