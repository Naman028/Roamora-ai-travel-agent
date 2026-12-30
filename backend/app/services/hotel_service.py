"""
Hotel service using Booking.com API
"""
import logging
import os
import httpx
from datetime import date
from typing import Optional, List
from backend.app.models.chat_models import HotelInfo
from backend.app.core.config import get_api_key
from backend.app.features.planner.data.guard import Guard, ProviderRefused
from backend.app.services.location_service import Place, country_code, country_name, find_place
from backend.app.core.observability import log_operation_failure
from backend.app.core.tls import tls_context

logger = logging.getLogger(__name__)
NEAR_KM = 50
# City IDs do not change, and every lookup costs one request of the monthly quota.
CITY_ID_SECONDS = 30 * 24 * 3600

# Shared by every HotelService, because they all use the same quota. No request is sent beyond the limit of this process.
# shortcut: every restart and every further process gets the whole limit again, so hotels stay off unless a limit is set; count in the database before public use.
RESET_DAY = int(os.getenv("ROAMORA_HOTEL_QUOTA_RESET_DAY") or 11)
if not 1 <= RESET_DAY <= 28:  # a later day does not exist in every month
    raise ValueError("ROAMORA_HOTEL_QUOTA_RESET_DAY must be 1 to 28")
hotel_guard = Guard(ttl=30 * 60, timeout=20, monthly_limit=int(os.getenv("ROAMORA_HOTEL_MONTHLY_LIMIT") or 0), reset_day=RESET_DAY, limit_pause=3600)


def _has_data(answer: dict) -> bool:
    """The provider also reports errors with status 200; those are not remembered."""
    return bool(answer.get("data"))

class HotelService:
    """Service for hotel information using Booking.com API"""
    
    def __init__(self):
        self.rapidapi_key = get_api_key("RAPIDAPI_KEY")
        self.rapidapi_host = os.getenv("RAPIDAPI_HOST", "booking-com15.p.rapidapi.com")
        self.base_url = f"https://{self.rapidapi_host}"
        
        if not self.rapidapi_key:
            logger.warning(
                "service_disabled operation=hotels reason=missing_api_key"
            )
    
    async def search_hotels(self, destination: str | Place, check_in: str, 
                           check_out: str, guests: int = 1) -> Optional[List[HotelInfo]]:
        """
        Search for hotels in a destination
        
        Args:
            destination: Destination city, or a resolved place
            check_in: Check-in date (YYYY-MM-DD)
            check_out: Check-out date (YYYY-MM-DD)
            guests: Number of guests
            
        Returns:
            List of HotelInfo objects or None if error
        """
        if not self.rapidapi_key:
            return None
        
        headers = {
            "X-RapidAPI-Key": self.rapidapi_key,
            "X-RapidAPI-Host": self.rapidapi_host
        }
        
        # First, get the destination ID
        place = await find_place(destination)
        if place is None:
            return None
        dest_id = await self._get_destination_id(place, headers)
        if not dest_id:
            return None
        
        # Search for hotels
        url = f"{self.base_url}/api/v1/hotels/searchHotels"
        params = {
            "dest_id": dest_id,
            "search_type": "city",
            "arrival_date": check_in,
            "departure_date": check_out,
            "adults": guests,
            "room_qty": "1",
            "page": "1",
            "currency_code": "EUR",
            "languagecode": "en-us",
        }
        
        try:
            data = await hotel_guard.call(
                ("hotels", dest_id, check_in, check_out, guests), lambda: self._get(url, headers, params), keep=_has_data)
            hotels = []
            
            if "data" in data and "hotels" in data["data"]:
                nights = max((date.fromisoformat(check_out) - date.fromisoformat(check_in)).days, 1)
                for hotel_data in data["data"]["hotels"][:10]:  # Limit to 10 results
                    price = self._extract_price(hotel_data, nights)
                    hotel = HotelInfo(
                        name=hotel_data.get("property", {}).get("name", "Unknown Hotel"),
                        location=destination if isinstance(destination, str) else place.name,
                        price_per_night=price["price_per_night"],
                        price_total=price["price_total"],
                        taxes_excluded=price["taxes_excluded"],
                        currency=price["currency"],
                        pricing_basis="total_stay",
                        rating=hotel_data.get("property", {}).get("reviewScore"),
                        amenities=self._extract_amenities(hotel_data)
                    )
                    hotels.append(hotel)
            
            return hotels
            
        except httpx.HTTPStatusError as exc:
            log_operation_failure(
                logger, operation="hotel_search_request", error=exc
            )
            return None
        except Exception as exc:
            log_operation_failure(
                logger, operation="hotel_search_parse", error=exc
            )
            return None
    
    @staticmethod
    async def _get(url: str, headers: dict, params: dict) -> dict:
        async with httpx.AsyncClient(timeout=15.0, verify=tls_context()) as client:
            response = await client.get(url, headers=headers, params=params)
        response.raise_for_status()
        return response.json()

    async def _get_destination_id(self, place: Place, headers: dict) -> Optional[str]:
        """Booking.com ID of the city at this place; ``None`` rather than a city elsewhere."""
        url = f"{self.base_url}/api/v1/hotels/searchDestination"
        params = {"query": f"{place.name}, {country_name(place.country)}"}
        
        try:
            data = await hotel_guard.call(("city", place.key), lambda: self._get(url, headers, params), ttl=CITY_ID_SECONDS, keep=_has_data)
            here = [item for item in data.get("data") or [] if self._is_at(item, place)]
            return here[0].get("dest_id") if here else None
            
        except httpx.HTTPStatusError as exc:
            log_operation_failure(
                logger, operation="hotel_destination_request", error=exc
            )
            return None
        except (httpx.HTTPError, ProviderRefused) as exc:
            log_operation_failure(
                logger, operation="hotel_destination_connection", error=exc
            )
            return None
    
    @staticmethod
    def _is_at(item: dict, place: Place) -> bool:
        """Country and distance must both fit. Missing details count as "no": another city's hotels are worse than none."""
        try:
            code = str(item.get("cc1") or "").upper() or country_code(str(item.get("country") or ""))
            return (item.get("search_type") or item.get("dest_type")) == "city" and code == place.country and (
                place.distance_km(float(item["latitude"]), float(item["longitude"])) <= NEAR_KM)
        except (KeyError, TypeError, ValueError):
            return False

    def _extract_price(self, hotel_data: dict, nights: int) -> dict:
        """Extract the API's total-stay price and derive a display-only nightly price."""
        try:
            price_breakdown = (
                hotel_data.get("property", {}).get("priceBreakdown")
                or hotel_data.get("priceBreakdown")
                or {}
            )
            gross_price = price_breakdown.get("grossPrice", {})
            value = float(gross_price["value"])
            currency = str(gross_price.get("currency") or "EUR").upper()
            excluded = price_breakdown.get("excludedPrice") or {}
            same_currency = str(excluded.get("currency") or currency).upper() == currency
            taxes = float(excluded["value"]) if same_currency and excluded.get("value") is not None else None
            return {
                "price_per_night": round(value / max(nights, 1), 2),
                "price_total": round(value, 2),
                "taxes_excluded": None if taxes is None else round(taxes, 2),
                "currency": currency,
            }
        except (KeyError, TypeError, ValueError):
            return {"price_per_night": None, "price_total": None, "taxes_excluded": None, "currency": None}
    
    def _extract_amenities(self, hotel_data: dict) -> List[str]:
        """Extract amenities from hotel data"""
        try:
            property_info = hotel_data.get("property", {})
            amenities = property_info.get("importantFacilities", [])
            return amenities[:5]  # Limit to first 5 amenities
        except (AttributeError, TypeError):
            return []

# Global hotel service instance
hotel_service = HotelService()
