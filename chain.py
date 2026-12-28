"""Цепочка проверок без занятого сервера: паузу держит сам GitHub (wait timer окружения), а не sleep."""
import datetime as dt
import json
import os
import subprocess
import sys
from zoneinfo import ZoneInfo

REPO = os.environ["GITHUB_REPOSITORY"]
ME = int(os.environ["GITHUB_RUN_ID"])
MSK = ZoneInfo("Europe/Moscow")
# сколько минут запуск может не завершаться: на паузе — до ночной паузы с запасом, иначе он завис
LIMIT = {"waiting": 640}
STUCK = 25


def gh(*args):
    return subprocess.run(["gh", *args, "-R", REPO], capture_output=True, text=True, check=True).stdout.strip()


def alive():
    """Есть ли другая живая проверка (ждёт паузу или идёт). Зависшие отменяем."""
    now = dt.datetime.now(dt.timezone.utc)
    found = False
    for r in json.loads(gh("run", "list", "--workflow", "timer.yml", "--event", "workflow_dispatch",
                           "--limit", "20", "--json", "databaseId,status,createdAt")):
        if r["databaseId"] == ME or r["status"] == "completed":
            continue
        age = (now - dt.datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00"))).total_seconds() / 60
        if age <= LIMIT.get(r["status"], 640 + STUCK if r["status"] == "in_progress" else STUCK):
            found = True
        else:
            print("Отменяю зависшую проверку", r["databaseId"])
            subprocess.run(["gh", "run", "cancel", str(r["databaseId"]), "-R", REPO])
    return found


def pause(now):
    """Ночью (после последнего слота и до утра) — одна длинная пауза, днём — короткая."""
    minutes = now.hour * 60 + now.minute
    return "night" if minutes >= 23 * 60 + 20 else "day"


if __name__ == "__main__":
    if alive():
        print("Проверка уже ждёт своей очереди")
        sys.exit()
    dry = os.getenv("DRY") == "1"
    wait = "test" if dry and os.getenv("WAIT") in ("now", "test") else pause(dt.datetime.now(MSK))
    gh("workflow", "run", "timer.yml", "--ref", "main", "-f", f"wait={wait}", "-f", f"dry={int(dry)}")
    print("Следующая проверка поставлена, пауза:", wait)
