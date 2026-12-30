"""
Weather service using OpenWeatherMap API
"""
import logging
from datetime import UTC, datetime, timedelta

import httpx
from typing import Any, Optional
from backend.app.core.observability import log_operation_failure
from backend.app.models.chat_models import WeatherInfo
from backend.app.core.config import get_api_key
from backend.app.core.tls import tls_context
from backend.app.services.location_service import Place, find_place

logger = logging.getLogger(__name__)

class WeatherService:
    """Service for weather information"""
    
    def __init__(self):
        self.api_key = get_api_key("OPENWEATHERMAP_API_KEY")
        self.base_url = "https://api.openweathermap.org/data/2.5"
        
        if not self.api_key:
            logger.warning(
                "service_disabled operation=weather reason=missing_api_key"
            )
    
    @staticmethod
    def _describe(item: dict, language: Optional[str]) -> str:
        text = item["weather"][0]["description"]
        return text if language else text.title()

    async def get_current_weather(self, city: str | Place, language: Optional[str] = None) -> Optional[WeatherInfo]:
        """
        Get current weather for a city
        
        Args:
            city: Name of the city, or a resolved place
            language: Language of the description; English in title case if omitted
            
        Returns:
            WeatherInfo object or None if error
        """
        if not self.api_key:
            return None
        
        place = await find_place(city)
        if place is None:
            return None
        url = f"{self.base_url}/weather"
        params: dict[str, Any] = {
            "lat": place.latitude,
            "lon": place.longitude,
            "appid": self.api_key,
            "units": "metric"  # Use Celsius
        }
        if language:
            params["lang"] = language
        
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=tls_context()) as client:
                response = await client.get(url, params=params)
                
                response.raise_for_status()
                
                data = response.json()
                
                return WeatherInfo(
                    location=place.name,
                    country=place.country,
                    temperature=data["main"]["temp"],
                    description=self._describe(data, language),
                    humidity=data["main"]["humidity"],
                    wind_speed=data["wind"]["speed"]
                )
                
        except httpx.HTTPStatusError as exc:
            log_operation_failure(
                logger, operation="weather_current_request", error=exc
            )
            return None
        except Exception as exc:
            log_operation_failure(
                logger, operation="weather_current_parse", error=exc
            )
            return None
    
    async def get_weather_forecast(self, city: str | Place, days: int = 5, language: Optional[str] = None) -> Optional[list]:
        """
        Get weather forecast for a city
        
        Args:
            city: Name of the city, or a resolved place
            days: Number of days to forecast (max 5)
            language: Language of the description; English in title case if omitted
            
        Returns:
            List of forecast data or None if error
        """
        if not self.api_key:
            return None
        
        place = await find_place(city)
        if place is None:
            return None
        url = f"{self.base_url}/forecast"
        params: dict[str, Any] = {
            "lat": place.latitude,
            "lon": place.longitude,
            "appid": self.api_key,
            "units": "metric",
            "cnt": min(days * 8, 40)  # 8 forecasts per day, max 40
        }
        if language:
            params["lang"] = language
        
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=tls_context()) as client:
                response = await client.get(url, params=params)
                response.raise_for_status()
                
                data = response.json()
                
                offset = timedelta(seconds=data["city"]["timezone"])
                forecasts = []
                for item in data["list"][:days * 8]:  # Limit to requested days
                    forecasts.append({
                        "datetime": item["dt_txt"],
                        "local_date": (datetime.fromtimestamp(item["dt"], UTC) + offset).date().isoformat(),
                        "temperature": item["main"]["temp"],
                        "description": self._describe(item, language),
                        "precipitation": item["weather"][0]["id"] < 700,  # provider codes 2xx-6xx
                        "snow": 600 <= item["weather"][0]["id"] < 700,
                        "chance": item.get("pop"),  # 0 to 1, rain or snow
                        "utc_offset": data["city"]["timezone"],
                        "place": place.label("en"),
                        "humidity": item["main"]["humidity"],
                        "wind_speed": item["wind"]["speed"]
                    })
                
                return forecasts
                
        except httpx.HTTPStatusError as exc:
            log_operation_failure(
                logger, operation="weather_forecast_request", error=exc
            )
            return None
        except Exception as exc:
            log_operation_failure(
                logger, operation="weather_forecast_parse", error=exc
            )
            return None

# Global weather service instance
weather_service = WeatherService()
