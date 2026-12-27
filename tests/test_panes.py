"""A pane's toast must never wait on the thread that asks for it: evaluate_js needs the main thread (frozen window, 2026-12-25)."""
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import panes  # noqa: E402

free, said = threading.Event(), []


class Win:
    def evaluate_js(self, js):
        free.wait(5)                      # as pywebview: answers only once the main thread is free again
        said.append(js)


panes._window = Win()
t = time.time()
panes._notify("Скачано в Загрузки: файл.xlsx")
assert time.time() - t < 1, "the caller was held"
assert not said
free.set()
for _ in range(100):
    if said:
        break
    time.sleep(0.02)
assert said and "файл.xlsx" in said[0]
print("test_panes ok")