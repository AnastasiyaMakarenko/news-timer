"""Проверка расписания: если пора, запускает workflow в другом репозитории.

Куда смотреть и что запускать — в секретах (TARGET_REPO, FEED_URL, TOKEN), в логах они скрыты.
Время — SLOTS (по Москве). Если после очередного слота запись уже вышла — ничего не делаем.
Защита от лишних запусков и писем об ошибках: после сбоя ждём, в день не больше MAX_RUNS запусков.
"""
import datetime as dt
import json
import os
import subprocess
import urllib.request
from zoneinfo import ZoneInfo

WORKFLOW = "news.yml"
MSK = ZoneInfo("Europe/Moscow")
UTC = dt.timezone.utc
# 10 раз в день, равномерно с 9:00 до 22:00 по Москве
SLOTS = ["09:00", "10:25", "11:55", "13:20", "14:45", "16:15", "17:40", "19:05", "20:35", "22:00"]
SPECIAL = {}            # особые дни: "2026-12-31": ["10:00", "15:00"]
MAX_RUNS = 14           # запусков в день, вместе с неудачными
AFTER_FAIL_H = (3, 12)  # пауза после первого сбоя подряд / после второго и дальше


def decide(now, published, runs):
    """→ (сколько выпустить, почему). published — времена записей, runs — [(создан, статус, итог)], новые первыми."""
    slots = [dt.datetime.combine(now.date(), dt.time(*map(int, t.split(":"))), MSK)
             for t in SPECIAL.get(now.date().isoformat(), SLOTS)]
    due = [t for t in slots if t <= now]
    if not due:
        return 0, "слотов сегодня ещё не было"
    if published and max(published) >= due[-1]:
        return 0, f"слот {due[-1]:%H:%M} уже отработан"
    if any(st != "completed" and now - at < dt.timedelta(minutes=30) for at, st, _ in runs):
        return 0, "запуск уже идёт"
    if sum(at.astimezone(MSK).date() == now.date() for at, _, _ in runs) >= MAX_RUNS:
        return 0, f"сегодня уже {MAX_RUNS} запусков, до завтра хватит"
    fails = 0
    done = [(at, res) for at, st, res in runs if st == "completed" and res != "cancelled"]
    for _, res in done:
        if res == "success":
            break
        fails += 1
    if fails:
        hours = AFTER_FAIL_H[min(fails, len(AFTER_FAIL_H)) - 1]
        if now - done[0][0] < dt.timedelta(hours=hours):
            return 0, f"сбоев подряд: {fails}, пауза {hours} ч"
    today = sum(p.astimezone(MSK).date() == now.date() for p in published)
    return max(1, min(2, len(due) - today)), f"слот {due[-1]:%H:%M}"


def main():
    repo, feed = os.environ["TARGET_REPO"], os.environ["FEED_URL"]

    def gh(*args):
        r = subprocess.run(["gh", *args, "-R", repo], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"gh {args[0]} {args[1]}: ошибка: {r.stderr.strip()}")
        return r.stdout.strip()

    iso = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    now = dt.datetime.now(MSK)
    runs = [(iso(r["createdAt"]), r["status"], r["conclusion"]) for r in json.loads(
        gh("run", "list", "--workflow", WORKFLOW, "--limit", "40", "--json", "createdAt,status,conclusion"))]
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
