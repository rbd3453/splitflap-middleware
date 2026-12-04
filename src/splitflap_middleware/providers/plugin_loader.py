from __future__ import annotations

import importlib.util
import inspect
import logging
import sys
from pathlib import Path

from splitflap_middleware.providers.base import ProviderRegistry, RecipeProvider

logger = logging.getLogger("splitflap_middleware.plugins")


def load_plugins(plugins_dir: Path, registry: ProviderRegistry) -> list[str]:
    """Discover and register concrete RecipeProvider plugins from *.py files."""
    if not plugins_dir.exists() or not plugins_dir.is_dir():
        return []

    loaded_types: list[str] = []
    for plugin_file in sorted(plugins_dir.glob("*.py")):
        if plugin_file.name.startswith("_"):
            continue

        module_name = f"splitflap_plugin_{plugin_file.stem}_{abs(hash(plugin_file.resolve()))}"
        try:
            spec = importlib.util.spec_from_file_location(module_name, plugin_file)
            if spec is None or spec.loader is None:
                logger.warning("Skipping plugin %s: unable to create module spec", plugin_file)
                continue

            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)

            for _, obj in inspect.getmembers(module, inspect.isclass):
                if (
                    issubclass(obj, RecipeProvider)
                    and obj is not RecipeProvider
                    and not inspect.isabstract(obj)
                    and obj.__module__ == module.__name__
                ):
                    instance = obj()
                    registry.register(instance)
                    channel_type = instance.descriptor().type.strip().lower()
                    loaded_types.append(channel_type)
                    logger.info("Loaded plugin channel '%s' from %s", channel_type, plugin_file.name)
        except Exception as exc:
            sys.modules.pop(module_name, None)
            logger.warning("Failed to load plugin %s: %s", plugin_file.name, exc)

    return loaded_types
