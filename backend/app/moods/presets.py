"""Дефолтні настрої дому + детермінований fallback для AI-генерації.

Один список працює на обидва: сид (origin="default") і LLM-офлайн режим.
room_hint — людська назва кімнати (резолвер матчить регістронезалежно)."""

DEFAULT_MOODS = [
    {
        "name": "Christmas", "icon": "🎄",
        "description": "Warm golden lights, Christmas lights, carols, cocoa, and Home Alone.",
        "keywords": ["різдв", "christmas", "новий рік", "new year", "ялинк",
                     "cocoa", "какао", "xmas", "holiday"],
        "items": [
            {"slot": "lights", "room_hint": "Living Room",
             "params": {"color": "warm_gold", "brightness": 60}},
             {"slot": "music", "params": {"track": "Christmas carols", "volume": 40}},
            {"slot": "drink", "params": {"drink": "cacao", "minutes": 8}},
             {"slot": "movie", "params": {"title": "Home Alone"}},
        ],
    },
    {
        "name": "Romantic Evening", "icon": "❤️",
        "description": "Dim red lighting, smooth jazz, latte, and a comedy on screen.",
        "keywords": ["романт", "свічк", "свидан", "роман", "romantic", "валентин",
                     "candle", "date night", "valentine"],
        "items": [
            {"slot": "lights", "room_hint": "Living Room",
             "params": {"color": "red", "brightness": 25}},
             {"slot": "music", "params": {"track": "Smooth jazz for two", "volume": 25}},
            {"slot": "drink", "params": {"drink": "latte", "minutes": 6}},
             {"slot": "movie", "params": {"title": "Romantic comedy"}},
        ],
    },
    {
        "name": "Movie Night", "icon": "🎬",
        "description": "Dim lighting, soundtracks, espresso, and an action movie on the big screen.",
        "keywords": ["кіно", "фільм", "movie", "кінотеатр", "film night", "вечір кіно",
                     "cinema", "film"],
        "items": [
            {"slot": "lights", "room_hint": "Living Room",
             "params": {"color": "candle", "brightness": 10}},
             {"slot": "music", "params": {"track": "Movie soundtracks", "volume": 20}},
            {"slot": "drink", "params": {"drink": "espresso", "minutes": 4}},
             {"slot": "movie", "params": {"title": "Action movie"}},
        ],
    },
    {
        "name": "Party", "icon": "🎉",
        "description": "Bright pink lighting, a party playlist, and energy for the whole living room.",
        "keywords": ["свят", "party", "гості", "день народження", "birthday",
                     "вечірка", "celebration", "guests"],
        "items": [
            {"slot": "lights", "room_hint": "Living Room",
             "params": {"color": "pink", "brightness": 90}},
             {"slot": "music", "params": {"track": "Party hits", "volume": 60}},
            {"slot": "drink", "params": {"drink": "espresso", "minutes": 4}},
        ],
    },
    {
        "name": "Lazy Sunday", "icon": "🛋️",
        "description": "Soft warm lighting, lo-fi, cappuccino, and a favorite TV series.",
        "keywords": ["неділ", "ліни", "відпоч", "relax", "chill", "вихідний",
                     "lazy", "sunday", "weekend"],
        "items": [
            {"slot": "lights", "room_hint": "Living Room",
             "params": {"color": "candle", "brightness": 35}},
             {"slot": "music", "params": {"track": "Morning lo-fi", "volume": 25}},
            {"slot": "drink", "params": {"drink": "cappuccino", "minutes": 6}},
             {"slot": "movie", "params": {"title": "Favorite TV series"}},
        ],
    },
]


def preset_by_keywords(prompt: str) -> dict:
    """Детермінований вибір дефолтного настрою за ключовими словами промпту.

    Викликається лише коли LLM недоступний — щоб AI-фічі деградували чесно,
    а не падали. Нічого не пише у БД: повертає чернетку-словник."""
    p = (prompt or "").lower()
    best, best_score = None, 0
    for m in DEFAULT_MOODS:
        score = sum(1 for k in m.get("keywords", []) if k in p)
        if score > best_score:
            best, best_score = m, score
    if best is None:
        best = DEFAULT_MOODS[3]  # «Свято» — універсальний дефолт
    return best
