"""Public model id shown in Cline, and the id mlx_lm.server has actually loaded."""
PUBLIC_MODEL_ID = "qwen3.6-27b-local"
PUBLIC_MODEL_NAME = "Qwen3.6-27B (local)"
MLX_MODEL_ID = "default_model"          # any other id sent straight to mlx_lm may trigger a HuggingFace fetch
CONTEXT_WINDOW = 32768
MAX_TOKENS = 8192
BASE_URL = "http://127.0.0.1:47621/v1"
