"""Проверка расписания: если пора, запускает workflow в другом репозитории.

Куда смотреть и что запускать — в секретах (TARGET_REPO, FEED_URL, TOKEN), в логах они скрыты.
Время — SLOTS (по Москве). Если после очередного слота запись уже вышла — ничего не делаем.
Защита от лишних запусков и писем об ошибках: после сбоя ждём, в день не больше MAX_RUNS запусков.
"""
import datetime as dt
import json
import math
import os
import subprocess
import urllib.request
from zoneinfo import ZoneInfo

WORKFLOW = "news.yml"
MSK = ZoneInfo("Europe/Moscow")
UTC = dt.timezone.utc
# 5 выпусков в день по 2 записи = 10 в день, с 9:00 до 22:00 по Москве (пара за один запуск дешевле двух запусков)
SLOTS = ["09:00", "12:15", "15:30", "18:45", "22:00"]
SPECIAL = {}            # особые дни: "2026-12-31": ["10:00", "15:00"]
PER_SLOT = 2            # записей за выпуск
MAX_COUNT = 3           # не больше за один запуск (когда догоняем расписание)
TRIES = 2               # запусков на один выпуск, вместе с пустыми
MAX_RUNS = 8            # запусков в день, вместе с неудачными
MONTH_MIN = 750         # потолок минут в месяц: дошли — до следующего месяца ничего не запускаем
AFTER_FAIL_H = (3, 12)  # пауза после первого сбоя подряд / после второго и дальше


def decide(now, published, runs):
    """→ (сколько выпустить, почему). published — времена записей,
    runs — [(создан, статус, итог, минут)], новые первыми."""
    slots = [dt.datetime.combine(now.date(), dt.time(*map(int, t.split(":"))), MSK)
             for t in SPECIAL.get(now.date().isoformat(), SLOTS)]
    due = [t for t in slots if t <= now]
    if not due:
        return 0, "выпусков сегодня ещё не было"
    need = PER_SLOT * len(due) - sum(p.astimezone(MSK).date() == now.date() for p in published)
    if need <= 0:
        return 0, f"выпуск {due[-1]:%H:%M} уже отработан"
    if any(st != "completed" and now - at < dt.timedelta(minutes=30) for at, st, _, _ in runs):
        return 0, "запуск уже идёт"
    spent = sum(m for at, _, _, m in runs if at.astimezone(UTC).strftime("%Y-%m") == now.astimezone(UTC).strftime("%Y-%m"))
    if spent >= MONTH_MIN:
        return 0, f"месячный потолок {MONTH_MIN} мин исчерпан"
    if sum(at.astimezone(MSK).date() == now.date() for at, _, _, _ in runs) >= MAX_RUNS:
        return 0, f"сегодня уже {MAX_RUNS} запусков, до завтра хватит"
    if sum(at >= due[-1] for at, _, _, _ in runs) >= TRIES:
        return 0, f"на выпуск {due[-1]:%H:%M} попытки потрачены, ждём следующий"
    fails = 0
    done = [(at, res) for at, st, res, _ in runs if st == "completed" and res != "cancelled"]
    for _, res in done:
        if res == "success":
            break
        fails += 1
    if fails:
        hours = AFTER_FAIL_H[min(fails, len(AFTER_FAIL_H)) - 1]
        if now - done[0][0] < dt.timedelta(hours=hours):
            return 0, f"сбоев подряд: {fails}, пауза {hours} ч"
    return min(MAX_COUNT, need), f"выпуск {due[-1]:%H:%M}, за месяц {spent} мин"


def main():
    repo, feed = os.environ["TARGET_REPO"], os.environ["FEED_URL"]

    def gh(*args):
        r = subprocess.run(["gh", *args, "-R", repo], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"gh {args[0]} {args[1]}: ошибка: {r.stderr.strip()}")
        return r.stdout.strip()

    iso = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    now = dt.datetime.now(MSK)
    runs = [(iso(r["createdAt"]), r["status"], r["conclusion"],
             max(1, math.ceil((iso(r["updatedAt"]) - iso(r["startedAt"])).total_seconds() / 60))) for r in json.loads(
        gh("run", "list", "--workflow", WORKFLOW, "--limit", "300",
           "--json", "createdAt,startedAt,updatedAt,status,conclusion"))]
    req = urllib.request.Request(f"{feed}?t={int(now.timestamp())}",
                                 headers={"Cache-Control": "no-cache", "User-Agent": "Mozilla/5.0 (timer)"})
    published = [iso(n["published"]) for n in json.load(urllib.request.urlopen(req, timeout=30))["items"]]
    count, why = decide(now, published, runs)
    if not count:
        print("Ждём:", why)
    elif os.getenv("DRY") == "1":
        print(f"Холостой режим: запустил бы {count} ({why})")
    else:
        gh("workflow", "run", WORKFLOW, "--ref", "main", "-f", f"count={count}")
        print(f"Запущено: {count} ({why})")


if __name__ == "__main__":
    main()
