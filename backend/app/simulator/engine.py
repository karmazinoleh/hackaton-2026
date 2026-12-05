"""Home Engine — симулятор + менеджер стану всіх девайсів.

Один тік = одна віртуальна хвилина:
  occupants.step -> фізика девайсів -> облік лічильників -> персист + WS.
"""
import math
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..events import EventBus
from ..models import Device, EventLog, ResourceUsage, Room, User
from ..ws import WSHub
from ..devices import build
from .occupants import Occupants
from .tariffs import minute_of_day, tariff_at

AMBIENT_BASE, AMBIENT_AMP = 20.5, 2.5
FLUSH_EVERY_MIN = 5
# R13: у batch-прогоні flush що-ві годину (по-денні тотали ті самі;
# гранулярність рядків ResourceUsage — годинна) — 2 коміти/год замість
# 4 (flush 30 хв + persist_buffer 60 хв)
FLUSH_EVERY_MIN_BATCH = 60


class HomeEngine:
    def __init__(self, bus: EventBus, hub: WSHub) -> None:
        self.bus = bus
        self.hub = hub
        self.devices: dict[str, object] = {}
        self.occupants = Occupants()
        self._kwh_acc: dict[str, float] = {}
        self._last_flush_minute = -1
        # R13: batch-режим (generate_history) — персист девайсів пакетується
        # на межах flush-ів, WS-прогрес іде погодинно замість щохвилинного tick
        self.batch_mode = False
        self._dirty_buffer: list[tuple[str, dict]] = []
        self.gen_start: datetime | None = None   # для pct у history_progress
        self.gen_target: datetime | None = None

    # ---------- завантаження ----------
    def load(self) -> None:
        db: Session = SessionLocal()
        try:
            self.devices = {}
            for row in db.query(Device).all():
                self.devices[row.id] = build(row)
        finally:
            db.close()

    # ---------- ambient ----------
    def ambient(self, now: datetime) -> float:
        m = minute_of_day(now)
        return AMBIENT_BASE + AMBIENT_AMP * math.sin(2 * math.pi * (m - 240) / 1440)

    # ---------- універсальний виконавець дій ----------
    def do_action(self, device_id: str, action: str, params: dict,
                  now: datetime, source: str = "user") -> dict:
        dev = self.devices[device_id]
        dev.apply_action(action, params, now)
        result = dict(dev.state)
        db: Session = SessionLocal()
        try:
            db.add(EventLog(ts=now, device_id=device_id, kind="action",
                            payload={"action": action, "params": params}, source=source))
            row = db.get(Device, device_id)
            row.state = dict(dev.state)
            db.commit()
        finally:
            db.close()
        self.bus.device_action(now, device_id, action, params, source, result)
        self.hub.broadcast_sync("device_state", {"id": device_id, "state": result,
                                                 "source": source, "action": action})
        return result

    # ---------- симуляційні події ----------
    def sim_motion(self, sensor_id: str, now: datetime) -> None:
        dev = self.devices[sensor_id]
        dev.mark_motion(now)
        self._log_raw(now, sensor_id, "motion", {}, "sim")
        self.hub.broadcast_sync("device_state", {"id": sensor_id, "state": dict(dev.state)})

    def sim_presence(self, value: str, now: datetime) -> None:
        dev = self.devices["presence_hall"]
        dev.set_presence(value, now)
        self._log_raw(now, "presence_hall", "presence", {"presence": value}, "sim")
        self.hub.broadcast_sync("device_state", {"id": "presence_hall",
                                                 "state": dict(dev.state)})

    def sim_water_draw(self, liters: float, now: datetime) -> None:
        boiler = self.devices.get("boiler_bath")
        if boiler:
            boiler.draw_hot_water(liters, self.ambient(now))
        self._log_raw(now, "boiler_bath", "water_draw", {"liters": liters}, "sim")
        db: Session = SessionLocal()
        try:
            price = (tariff_at(db, "liters", now).price
                     if tariff_at(db, "liters", now) else 0.012)
            db.add(ResourceUsage(ts=now, device_id="boiler_bath", kind="liters",
                                 amount=liters, cost_pln=round(liters * price, 4), price=price))
            wm = self.devices.get("water_meter_main")
            if wm:
                wm.add_liters(liters)
                db.get(Device, "water_meter_main").state = dict(wm.state)
            db.commit()
        finally:
            db.close()

    def _log_raw(self, now: datetime, device_id: str, kind: str, payload: dict, source: str) -> None:
        db: Session = SessionLocal()
        try:
            db.add(EventLog(ts=now, device_id=device_id, kind=kind, payload=payload, source=source))
            db.commit()
        finally:
            db.close()

    # ---------- головний тік ----------
    def tick(self, now: datetime) -> None:
        amb = self.ambient(now)
        self.occupants.step(now, self)

        total_w = 0.0
        dirty: list[tuple[str, dict]] = []
        for dev_id, dev in self.devices.items():
            if self.batch_mode:
                # R13: контракт «фізика мутує state + ставить dirty» — у batch
                # достатньо dev.dirty, копію prev не тримаємо (35 девайсів × 43 тис.
                # хвилин економить десятки відсотків часу прогону)
                dev.tick(now, 1, amb)
                pw = dev.state.get("power_w") or 0.0
                if pw:
                    self._kwh_acc[dev_id] = self._kwh_acc.get(dev_id, 0.0) + pw / 60.0 / 1000.0
                total_w += pw
                if dev.dirty:
                    dev.dirty = False
                    dirty.append((dev_id, dict(dev.state)))
                continue
            prev = dict(dev.state)
            dev.tick(now, 1, amb)
            if dev.state.get("power_w"):
                self._kwh_acc[dev_id] = self._kwh_acc.get(dev_id, 0.0) + dev.state["power_w"] / 60.0 / 1000.0
            total_w += dev.state.get("power_w", 0.0)
            if dev.dirty or dev.state != prev:
                dev.dirty = False
                dirty.append((dev_id, dict(dev.state)))

        # фізика не генерує EventLog (тільки дискретні дії) — лише персист стану;
        # у batch-режимі (R13) пакетуємо на межу flush-а — той самий стан у БД
        if dirty:
            if self.batch_mode:
                self._dirty_buffer.extend(dirty)
            else:
                db: Session = SessionLocal()
                try:
                    for dev_id, st in dirty:
                        row = db.get(Device, dev_id)
                        if row:
                            row.state = st
                    db.commit()
                finally:
                    db.close()

        # лічильники: кожні 5 хвилин (у batch-прогоні — що-ві годину разом
        # із скиданням буфера станів девайсів)
        cadence = FLUSH_EVERY_MIN_BATCH if self.batch_mode else FLUSH_EVERY_MIN
        if (self._last_flush_minute < 0
                or (minute_of_day(now) - self._last_flush_minute) % cadence == 0):
            if any(self._kwh_acc.values()):
                self._flush_usage(now, total_w)
            self._last_flush_minute = minute_of_day(now)
            if self.batch_mode:
                self._persist_buffer()

        em = self.devices.get("energy_meter_main")
        if em:
            em.add_kwh(0.0, round(total_w))  # current_w live-оновлення
        if self.batch_mode:
            # R13: замість щохвилинного tick-флуду — погодинний прогрес генерації
            if now.minute == 0:
                pct = 0.0
                if self.gen_start and self.gen_target and self.gen_target > self.gen_start:
                    pct = max(0.0, min(1.0, (now - self.gen_start).total_seconds()
                                       / (self.gen_target - self.gen_start).total_seconds()))
                self.hub.broadcast_sync("history_progress", {
                    "now": str(now), "pct": round(pct, 3)})
                self._persist_buffer()
        else:
            self.hub.broadcast_sync("tick", {"now": str(now), "total_w": round(total_w, 1)})

    def _persist_buffer(self) -> None:
        """Скинути накопичені batch-зміни станів девайсів у БД (R13)."""
        if not self._dirty_buffer:
            return
        # останній стан девайса виграє (буфер у хронологічному порядку)
        latest: dict[str, dict] = {}
        for dev_id, st in self._dirty_buffer:
            latest[dev_id] = st
        db: Session = SessionLocal()
        try:
            rows = {r.id: r for r in db.query(Device)
                    .filter(Device.id.in_(list(latest))).all()}
            for dev_id, st in latest.items():
                row = rows.get(dev_id)
                if row:
                    row.state = st
            db.commit()
        finally:
            db.close()
        self._dirty_buffer = []

    def flush_pending(self, now: datetime) -> None:
        """Фінальний зброс наприкінці batch-прогону: хвіст лічильників (до 5 хв)
        і buffered стани — щоб БД була консистентна з по-хвилинним тіком."""
        total_w = sum(float(d.state.get("power_w") or 0.0) for d in self.devices.values())
        if any(self._kwh_acc.values()) or self._dirty_buffer:
            self._flush_usage(now, total_w)
        self._persist_buffer()

    def _flush_usage(self, now: datetime, total_w: float) -> None:
        db: Session = SessionLocal()
        try:
            t = tariff_at(db, "kwh", now)
            price = t.price if t else 0.85
            total = 0.0
            for dev_id, kwh in self._kwh_acc.items():
                # нетто: розряд батареї (kwh < 0) зменшує імпорт дому (E5);
                # по-девайсні рядки пишемо лише для споживання
                total += kwh
                if kwh <= 0:
                    continue
                db.add(ResourceUsage(ts=now, device_id=dev_id, kind="kwh", amount=round(kwh, 5),
                                     cost_pln=round(kwh * price, 4), price=price))
            self._kwh_acc = {}
            if total > 0:
                db.add(ResourceUsage(ts=now, device_id=None, kind="kwh", amount=round(total, 5),
                                     cost_pln=round(total * price, 4), price=price))
                em = self.devices.get("energy_meter_main")
                if em:
                    em.add_kwh(total, 0.0)
                    row = db.get(Device, "energy_meter_main")
                    if row:
                        row.state = dict(em.state)
            db.commit()
        finally:
            db.close()

    # ---------- снапшоти ----------
    def snapshot(self) -> dict:
        db: Session = SessionLocal()
        try:
            rooms = db.query(Room).order_by(Room.id).all()
            out = []
            for r in rooms:
                out.append({
                    "id": r.id, "name": r.name, "plan_rect": r.plan_rect,
                    "devices": [self._device_public(d) for d in self.devices.values()
                                if d.room_id == r.id],
                })
            return {"rooms": out}
        finally:
            db.close()

    def _device_public(self, dev) -> dict:
        return {"id": dev.device_id, "name": dev.name, "type": dev.type,
                "state": dict(dev.state),
                "plan_pos": dev.config.get("plan_pos")}

    def users(self) -> list:
        db: Session = SessionLocal()
        try:
            return db.query(User).all()
        finally:
            db.close()
