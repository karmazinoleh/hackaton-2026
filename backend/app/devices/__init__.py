"""Імпорт плагінів -> автореєстрація в DeviceRegistry (Plugin pattern)."""
from . import access, appliances, energy, kitchen, media, sensors, thermal  # noqa: F401
from .registry import REGISTRY, build, manifests  # noqa: F401
