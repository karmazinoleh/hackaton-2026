"""Юніт-тести людського fallback-тексту (R14, issue #29).

Fallback-гілка (LLM офлайн) має показувати «Bathroom Light → Turn off»,
а не сирі `light_bathroom.turn_off`. Словник — `app/humanize.py`
(дзеркало фронтового `frontend/src/api/labels.ts`).

Запуск:  cd backend && .venv/bin/python -m tests.test_human_fallback
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.ai.daily import _fallback_text
from app.ai.miner import (_compose, _cron, _deterministic_draft,
                          _det_confidence, _fallback_explanation)
from app.humanize import action_human, actions_human, device_name
from app.models import Base, Device, Room
from app.prefs import set_llm_descriptions, use_llm_descriptions
from app.ai.schemas import HabitSuggestion

RAW = "light_bathroom.turn_off"
CAND = {
    "pattern_key": "weekday|84|" + "->".join([RAW, "light_kitchen.turn_off"]),
    "day_class": "weekday",
    "bucket_start_min": 84,
    "approx_time": "01:24",
    "sequence": [
        {"device": "light_bathroom", "action": "turn_off"},
        {"device": "light_kitchen", "action": "turn_off"},
    ],
    "days": ["2026-12-03", "2026-12-04", "2026-12-05"],
    "streak": 3,
}


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Room(name="Bathroom"))
    db.add(Room(name="Kitchen"))
    db.flush()
    db.add(Device(id="light_bathroom", room_id=1, type="light",
                  name="Bathroom Light", config={}, state={}))
    db.add(Device(id="light_kitchen", room_id=2, type="light",
                  name="Kitchen Light", config={}, state={}))
    db.commit()
    return db


def test_fallback_explanation_human_names():
    db = _db()
    text = _fallback_explanation(db, CAND)
    assert "Bathroom Light → Turn off" in text
    assert "Kitchen Light → Turn off" in text
    assert RAW not in text
    assert "light_kitchen.turn_off" not in text
    # решта речення без змін: час, день тижня, streak
    assert "at 01:24 on weekdays" in text
    assert "for 3 consecutive days" in text


def test_deterministic_draft_name_and_explanation_human():
    db = _db()
    draft = _deterministic_draft(db, CAND)
    # назва правила з людських назв (кандидат у /rules теж читається)
    assert draft["name"] == ("Habit: Bathroom Light → Turn off, "
                             "Kitchen Light → Turn off at 01:24")
    assert RAW not in draft["name"]
    assert "Bathroom Light → Turn off" in draft["explanation"]
    assert RAW not in draft["explanation"]
    # дії чернетки лишаються СИРИМИ — це контракт валідатора/рушія
    assert draft["actions"] == [
        {"device": "light_bathroom", "action": "turn_off", "params": {}},
        {"device": "light_kitchen", "action": "turn_off", "params": {}},
    ]


def test_fallback_summary_forgotten_devices_human():
    db = _db()
    digest = {
        "date": "2026-12-05", "actions_count": 12, "total_kwh": 5.2,
        "total_cost_pln": 3.1, "total_liters": 40.0,
        "forgotten_devices": [{"device": "light_bathroom", "since": "23:00"}],
    }
    text = _fallback_text(digest, db)
    assert "Devices left on: Bathroom Light" in text
    assert "light_bathroom" not in text.replace("light_bathroom.turn_off", "")
    assert RAW not in text


def test_humanize_module_edges():
    db = _db()
    # невідомий девайс -> сире id, не падаємо
    assert device_name(db, "ghost_device") == "ghost_device"
    # параметри людськими лейблами (паритет labels.ts)
    assert action_human(db, "light_bathroom", "set_mode",
                        {"mode": "off"}) == "Bathroom Light → Mode: Off"
    # перелік дій
    assert actions_human(db, CAND["sequence"]) == (
        "Bathroom Light → Turn off, Kitchen Light → Turn off")


class _LLMOn:
    """Стаб живого LLM: available=True, виклик = провал тесту (не має траплятись)."""
    available = True

    def generate_json(self, prompt, schema):
        raise AssertionError("LLM called while llm_descriptions is OFF")


def test_llm_descriptions_gate_off_forces_deterministic():
    """R14-розширення: гейт вимкнено -> майнер іде детерміновано, 0 токенів."""
    db = _db()
    assert use_llm_descriptions(db) is True          # дефолт — LLM дозволено
    set_llm_descriptions(db, False)
    assert use_llm_descriptions(db) is False
    explanation, confidence, draft, tokens = _compose(_LLMOn(), CAND, db)
    # детермінована гілка: людські назви, сирий id не просочується
    assert "Bathroom Light → Turn off" in explanation
    assert RAW not in explanation
    assert RAW not in draft["name"]
    assert confidence == _det_confidence(CAND)


def test_llm_descriptions_gate_on_uses_llm():
    db = _db()
    set_llm_descriptions(db, True)

    class _LLM:
        available = True
        tokens_est = 5000
        calls = 0

        def generate_json(self, prompt, schema):
            self.calls += 1
            return HabitSuggestion(
                explanation="ignored",
                confidence=0.9,
                observation="the bathroom and kitchen lights have been turned off "
                            "at 23:00, for the past 3 days",
                routine="a regular bedtime routine",
                rule={"name": "LLM rule", "type": "dynamic",
                      "trigger": {"kind": "time", "cron": "0 23 * * *"},
                      "actions": [{"device": s["device"], "action": s["action"],
                                   "params": {}} for s in CAND["sequence"]],
                      "context_guard": None, "explanation": "ignored"})

    llm = _LLM()
    explanation, _, draft, tokens = _compose(llm, CAND, db)
    assert llm.calls == 1
    # ФІКСОВАНИЙ СТИЛЬ: фінальне речення збирає майнер, не модель
    assert explanation == ("We noticed that the bathroom and kitchen lights have "
                           "been turned off at 23:00, for the past 3 days. "
                           "This looks like a regular bedtime routine, so we "
                           "suggest automating it to save you a tap. "
                           "You can adjust or disable this anytime.")
    # той самий текст іде в чернетку правила (побачить /rules після accept)
    assert draft["explanation"] == explanation
    # час/день тижня — тільки з даних (контракт майнера не зсунутий)
    assert draft["trigger"] == {"kind": "time", "cron": _cron(CAND)}


def test_llm_explanation_style_survives_missing_parts():
    """Модель дала не всі частини -> стиль не ламається: observation добираємо
    з даних (людські назви), routine — загальний. Хвіст речення однаковий."""
    db = _db()
    set_llm_descriptions(db, True)

    class _LLM:
        available = True
        tokens_est = 5000

        def generate_json(self, prompt, schema):
            return HabitSuggestion(
                confidence=0.8,
                rule={"name": "R", "type": "dynamic",
                      "trigger": {"kind": "time", "cron": _cron(CAND)},
                      "actions": [{"device": s["device"], "action": s["action"],
                                   "params": {}} for s in CAND["sequence"]],
                      "context_guard": None, "explanation": ""})

    explanation, _, draft, tokens = _compose(_LLM(), CAND, db)
    assert explanation.startswith("We noticed that ")
    assert "Bathroom Light" in explanation and RAW not in explanation
    assert explanation.endswith(
        "This looks like a regular routine, so we suggest automating it to "
        "save you a tap. You can adjust or disable this anytime.")
    assert draft["explanation"] == explanation


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів людського fallback-тексту (R14)")


if __name__ == "__main__":
    main()
