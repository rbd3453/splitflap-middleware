from splitflap_middleware.providers.base import (
    PROVIDER_REGISTRY,
    ProviderContext,
    ProviderRegistry,
    RecipeProvider,
    default_registry,
    get_provider,
    list_providers,
    register_provider,
)
from splitflap_middleware.providers.clock import ClockProvider
from splitflap_middleware.providers.flights import FlightsProvider
from splitflap_middleware.providers.plugin_loader import load_plugins
from splitflap_middleware.providers.quotes import QuotesProvider
from splitflap_middleware.providers.sports import SportsProvider
from splitflap_middleware.providers.spotify import SpotifyProvider
from splitflap_middleware.providers.stocks import StocksProvider
from splitflap_middleware.providers.weather import WeatherProvider

for _provider in (
    WeatherProvider(),
    ClockProvider(),
    SportsProvider(),
    FlightsProvider(),
    QuotesProvider(),
    StocksProvider(),
    SpotifyProvider(),
):
    register_provider(_provider)

__all__ = [
    "PROVIDER_REGISTRY",
    "ProviderContext",
    "ProviderRegistry",
    "RecipeProvider",
    "default_registry",
    "get_provider",
    "list_providers",
    "load_plugins",
    "register_provider",
]
