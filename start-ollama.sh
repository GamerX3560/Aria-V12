#!/bin/bash
# ARIA Ollama Launcher — Gemma 4 E4B on AMD RX 6600 (ROCm)
# Optimized to fit within ~6GB VRAM on 8GB card

# ─── GPU Environment ─────────────────────────────────────
export HSA_OVERRIDE_GFX_VERSION=10.3.0     # RX 6600 = gfx1032
export OLLAMA_HOST=127.0.0.1:11435
export OLLAMA_MODELS="$HOME/.ollama/models"

# ─── Memory Optimization (CRITICAL for 8GB VRAM) ────────
export OLLAMA_NUM_PARALLEL=1               # Single request — no doubled KV cache
export OLLAMA_FLASH_ATTENTION=1            # FlashAttention saves VRAM
export OLLAMA_CONTEXT_LENGTH=2048          # Voice assistant needs only 2K context

# ─── GPU Selection ───────────────────────────────────────
export ROCR_VISIBLE_DEVICES=0              # First GPU
export GPU_MAX_ALLOC_PERCENT=95

# ROCm library paths
export LD_LIBRARY_PATH="/opt/rocm/lib:$LD_LIBRARY_PATH"

OLLAMA_BIN="/usr/bin/ollama"
LOG_FILE="/tmp/ollama-aria.log"

# Check if already running on our port
if curl -s http://127.0.0.1:11435/api/version >/dev/null 2>&1; then
    echo "✓ Ollama already running on port 11435"
    $OLLAMA_BIN list
    echo ""
    echo "Loaded models:"
    curl -s http://127.0.0.1:11435/api/ps | python3 -c "
import sys, json
d = json.load(sys.stdin)
for m in d.get('models', []):
    t=m.get('size',0); v=m.get('size_vram',0)
    print(f'  {m[\"name\"]}: {v/1e9:.1f}GB VRAM / {t/1e9:.1f}GB total ({v/t*100:.0f}% GPU)')
" 2>/dev/null
    exit 0
fi

# Kill any existing ollama
killall ollama 2>/dev/null
sleep 1

echo "Starting Ollama ROCm on port 11435 (RX 6600 GPU)..."
echo "  VRAM Optimizations:"
echo "    NUM_PARALLEL=1, KV_CACHE=q8_0, CTX=2048, FLASH_ATTN=on"
echo ""

nohup $OLLAMA_BIN serve > "$LOG_FILE" 2>&1 &
sleep 3

if curl -s http://127.0.0.1:11435/api/version >/dev/null 2>&1; then
    echo "✓ Ollama started"
    # Show GPU detection
    grep -E "inference compute|vram" "$LOG_FILE" | tail -3
    echo ""
    $OLLAMA_BIN list
else
    echo "✗ Failed to start. Log:"
    tail -20 "$LOG_FILE"
    exit 1
fi
