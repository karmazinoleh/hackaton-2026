"""Медіа-прилади для настроїв дому (moods): колонка і телевізор.

Фізика тривіальна (кілька ват споживання) — головне тут МАНІФЕСТ: дії
play_music/play_movie єдиним джерелом правди для валідатора, фронту і LLM.
"""
from datetime import datetime

from .base import BaseDevice
from .registry import register


@register
class Speaker(BaseDevice):
    type = "speaker"
    display = "Speaker"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
            "playing": {"type": "bool", "readonly": True, "label": "Playing"},
            "track": {"type": "string", "readonly": True, "label": "Track / playlist"},
            "volume": {"type": "number", "min": 0, "max": 100, "label": "Volume"},
            "power_w": {"type": "number", "readonly": True, "label": "Power draw"},
        },
        "actions": {
            "play_music": {"params": {
                "track": {"type": "string"},
                "volume": {"type": "number", "min": 0, "max": 100, "default": 35},
            }},
            "stop": {"params": {}},
        },
        "telemetry": ["playing", "track", "volume", "power_w"],
        "defaults": {"config": {"watts": 15}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "playing": False, "track": "", "volume": 35, "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "play_music":
            track = str(params.get("track", "")).strip()
            if not track:
                return  # без назви треку нічого не граємо (валідатор ловить вище)
            self._set(power="on", playing=True, track=track,
                      volume=float(params.get("volume", self.state.get("volume", 35))))
        elif action == "stop":
            self._set(power="off", playing=False)
        else:
            super().apply_action(action, params, now)
        self._update_w()

    def _update_w(self) -> None:
        self._set(power_w=self.config.get("watts", 15) if self.state["playing"] else 0)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        self._update_w()


@register
class TV(BaseDevice):
    type = "tv"
    display = "TV"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
            "playing": {"type": "bool", "readonly": True, "label": "Playing"},
            "title": {"type": "string", "readonly": True, "label": "Movie / show"},
            "power_w": {"type": "number", "readonly": True, "label": "Power draw"},
        },
        "actions": {
            "play_movie": {"params": {"title": {"type": "string"}}},
            "turn_off": {"params": {}},
        },
        "telemetry": ["playing", "title", "power_w"],
        "defaults": {"config": {"watts": 110}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "playing": False, "title": "", "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "play_movie":
            title = str(params.get("title", "")).strip()
            if not title:
                return
            self._set(power="on", playing=True, title=title)
        elif action == "turn_off":
            self._set(power="off", playing=False)
        else:
            super().apply_action(action, params, now)
        self._update_w()

    def _update_w(self) -> None:
        self._set(power_w=self.config.get("watts", 110) if self.state["playing"] else 0)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        self._update_w()
