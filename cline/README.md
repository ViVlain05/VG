# Cline Desktop + Qwen3.6-27B (MLX, локально)

Основной способ: приложение **Cline Qwen** в `/Applications`.
Кликни иконку — загрузится локальная модель и откроется Cline. Закрой Cline — модель выгрузится и память освободится.

Модель: `mlx-community/Qwen3.6-27B-4bit` (16 ГБ) в `~/Library/Application Support/VG/models/Qwen3.6-27B-4bit`.
Сервер: `mlx_lm.server` на `http://127.0.0.1:47621/v1`, model id `qwen3.6-27b-local` (в списке Cline: «Qwen3.6-27B (local)»), контекст 32K, ответы до 8192 токенов,
размышления выключены (быстрее; `--think` включает).

## Запуск / остановка
- Запуск: двойной клик по `/Applications/Cline Qwen.app`. Выгружает FLUX / Local AI из VG, грузит модель (1–3 мин), открывает Cline. Если модель уже в памяти — сразу открывает Cline.
- Остановка: закрой окно Cline. Страховка — авто-выгрузка через 30 мин без запросов.
- Если не хватает памяти (нужно ≈ 17 ГБ), появится диалог; «Всё равно запустить» обходит только проверку памяти (Mac будет свопить). Во время рендера (Premiere / AE / VM) запуск отклоняется без обхода.
- Запасные скрипты в `~/VG/cline/`: «Cline + Qwen — Start.command» / «Stop.command».
- Из терминала: `~/VG/.venv/bin/python ~/VG/cline/cline_model.py start|stop|status|test`.
- Пока модель Cline в памяти, VG отказывается грузить FLUX / Local AI (одна тяжёлая модель за раз).

## Настройка Cline
При каждом запуске Cline Qwen выставляет провайдер OpenAI Compatible (`http://127.0.0.1:47621/v1`, ключ `local`, модель `qwen3.6-27b-local` («Qwen3.6-27B (local)» — только она в выпадающем списке), контекст 32768) как выбранный по умолчанию, не трогая вход в аккаунт Cline.
Если вдруг снова выбран облачный Cline: Settings → API Provider → OpenAI Compatible, те же значения.
Шаблон: `providers.json.template` → `~/.cline/data/settings/providers.json`.

Любое имя модели, которое Cline всё же отправит (например старое `gpt-4o`), прокси на :47621 перенаправляет на уже загруженный Qwen — mlx_lm не ходит в HuggingFace.
