"""Shared market-structure analysis services for the Trading OS."""
from .engine import build_daily_market_map, calculate_cpr, save_daily_market_map

__all__ = ["build_daily_market_map", "calculate_cpr", "save_daily_market_map"]
from .store import MarketMapStore, MarketMapAlreadyExists, InvalidMarketMap

__all__ += ["MarketMapStore", "MarketMapAlreadyExists", "InvalidMarketMap"]
from .history import AngelOneIndexHistoryClient, normalize_index_candles
from .service import MarketMapGenerationError, generate_preopen_market_map

__all__ += [
    "AngelOneIndexHistoryClient", "normalize_index_candles",
    "MarketMapGenerationError", "generate_preopen_market_map",
]

from .consumer import read_market_map_status
__all__ += ["read_market_map_status"]

from .calendar import regular_session_status
__all__ += ["regular_session_status"]
