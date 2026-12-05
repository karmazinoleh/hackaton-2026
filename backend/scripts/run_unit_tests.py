#!/usr/bin/env python3
"""Раннер юніт-тестів бекенду (R3 / CI).

Кожен модуль backend/tests/test_*.py запускається окремим процесом рівно так,
як задокументовано в його докстрінгу: `python -m tests.<module>`. pytest не
використовується — свідомо, відповідно до стилю проєкту.

Контракт-сьют (tests/test_contract_*.py) тут НЕ запускається: він сам піднімає
окремий сервер на чистій tmp-БД (див. tests/test_contract_api.py).

Запуск:
    cd backend && .venv/bin/python scripts/run_unit_tests.py

Exit code = кількість провалених модулів.
"""
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def main() -> None:
    modules = sorted(
        p.stem for p in (BACKEND_DIR / "tests").glob("test_*.py")
        if not p.stem.startswith("test_contract"))
    if not modules:
        print("юніт-тестів не знайдено")
        sys.exit(1)
    failed: list[str] = []
    for m in modules:
        print(f"\n=== tests.{m} ===", flush=True)
        r = subprocess.run([sys.executable, "-m", f"tests.{m}"], cwd=BACKEND_DIR)
        if r.returncode != 0:
            failed.append(m)
    print(f"\n=== UNIT: {len(modules) - len(failed)}/{len(modules)} "
          f"тест-модулів зелених ===", flush=True)
    if failed:
        print("Провалені модулі: " + ", ".join(failed))
    sys.exit(len(failed))


if __name__ == "__main__":
    main()
