"""
Flight service using Flight API
"""
import logging
from typing import Optional, List
from backend.app.models.chat_models import FlightInfo
from backend.app.core.config import get_api_key

logger = logging.getLogger(__name__)

class FlightService:
    """Service for flight information"""
    
    def __init__(self):
        self.api_key = get_api_key("FLIGHT_API_KEY")

        if not self.api_key:
            logger.warning(
                "service_disabled operation=flights reason=missing_api_key"
            )
    
    async def search_flights(self, origin: str, destination: str, departure_date: str, 
                           return_date: Optional[str] = None) -> Optional[List[FlightInfo]]:
        """
        Search for flights between two cities
        
        Args:
            origin: Origin city/airport code
            destination: Destination city/airport code
            departure_date: Departure date (YYYY-MM-DD format)
            return_date: Return date for round-trip (optional)
            
        Returns:
            List of FlightInfo objects or None if error
        """
        if not self.api_key:
            return None
        
        # No production flight provider is implemented yet. Returning None keeps
        # availability explicitly unavailable; production must not invent options.
        return None

# Global flight service instance
flight_service = FlightService()
