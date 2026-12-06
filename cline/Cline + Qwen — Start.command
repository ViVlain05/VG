#!/bin/bash
# Запасной запуск из Терминала. Основной способ: /Applications/Cline Qwen.app
# Loads Qwen3.6-27B (MLX) for Cline Desktop and opens Cline. Frees VG's IMG / Local AI first; refuses during renders.
cd ~/VG || exit 1
~/VG/.venv/bin/python ~/VG/cline/cline_model.py start --open "$@"
echo
echo "Окно можно закрыть: модель остаётся в памяти и сама выгрузится через 30 мин без запросов или когда закроешь Cline (если запускал через Cline Qwen.app)."
echo "Остановить сразу: «Cline + Qwen — Stop.command». Включить размышления: добавить --think."
