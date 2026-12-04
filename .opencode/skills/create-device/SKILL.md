---
name: Create Device
description: Додати новий тип девайса розумного дому (плагін-патерн: один файл, маніфест, фізика) та засідити його у демо-дім
---

# Create Device — новий тип девайса

## Workflow

1. Прочитай `backend/app/devices/base.py` (BaseDevice + формат manifest) і
   `backend/app/devices/registry.py` (@register). Шаблон з готовими коментарями —
   `references/device_template.py` поруч із цим SKILL.md.
2. Створи клас у відповідному модулі `backend/app/devices/`
   (`appliances.py` — побутові, `thermal.py` — термічні, `access.py` — доступ,
   `sensors.py` — сенсори) або в новому файлі, додай import у `devices/__init__.py`.
3. **Manifest** (`state` / `actions` / `telemetry`, клас-атрибут `manifest`) —
   це контракт одразу для трьох споживачів:
   - `rules/validator.py` перевіряє дії/параметри;
   - фронтенд малює кнопки картки (значення `type` → іконка);
   - `ai/tools.py` показує LLM лише те, що є в маніфесті.
   Тому: enum для дискретних значень, `min/max` для чисел, `readonly` для телеметрії.
4. Фізика: реалізуй `tick(now, minutes, ambient_c)` — мутуй `self.state` і став
   `self._set(...)` (він ставить `dirty`); витрати енергії йдуть автоматично
   через `state["power_w"]` (рушій рахує кВт·год з нього).
5. Сенсово-незалежні дії — у `apply_action` через `self._set`.
6. Додай девайс у сід: `backend/app/seed.py` → `add_device("<id>", "<room>", "<type>", "<ім'я'>", config)`.

## Перевірка (обовʼязково)

```sh
cd backend
rm smarthome.db && .venv/bin/uvicorn app.main:app --port 8000 &
sleep 4
curl localhost:8000/api/devices/manifests | python3 -m json.tool | grep -A5 <type>
curl -X POST localhost:8000/api/devices/<id>/action -H "Content-Type: application/json" \
  -H "X-User-Id: 1" -d '{"action":"<дія>","params":{}}'
curl -X POST localhost:8000/api/rules/validate -H "Content-Type: application/json" \
  -H "X-User-Id: 1" -d '{"name":"t","type":"mandatory","trigger":{"kind":"time","cron":"0 6 * * *"},"actions":[{"device":"<id>","action":"<дія>","params":{}}]}'
# очікуємо {"ok":true,...}; потім kill %1
```

Якщо девайс «чутливий» (замки/двері) — став `sensitive = True` і в маніфесті дії
`"requires": "unlock"`: тоді RBAC вимагатиме окреме право, а чат не покаже дію без прав.

## Підводні камені

- Не хардкодь девайс-айді у фронтенді чи рушії — тільки у сіді/правилах.
- Охолодження/нагрів — через коефіцієнти в `config` (див. `thermal.py`), не магічні числа в коді.
- Спільна фізика для схожих приладів успадковується (`ThermalDevice._thermal_tick`).
