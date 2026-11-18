#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# Serve an open-weight LLM with vLLM on the DAU HPC cluster (OpenAI-compatible).
#
# BEFORE USING: confirm with the HPC admins that a long-running inference job is
# allowed, and replace the partition / account / time / module lines with the
# values from the cluster documentation (`sinfo`, `sacctmgr show assoc user=$USER`).
#
# Submit:   sbatch scripts/hpc/serve_vllm.slurm
# Find node: squeue -u $USER          (NODELIST column, e.g. gpu02)
# Tunnel from your laptop:
#   ssh -N -L 8001:<NODE>:8001 <user>@<hpc-login-host>
# Then in .env on the laptop:
#   LLM_BASE_URL=http://localhost:8001/v1
#   LLM_MODEL=<same value as MODEL below>
# ─────────────────────────────────────────────────────────────────────────────
#SBATCH --job-name=partiq-vllm
#SBATCH --partition=CHANGE_ME          # e.g. the RTX 6000 full-GPU or H200 partition
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=64G
#SBATCH --time=08:00:00
#SBATCH --output=logs/vllm-%j.out

set -euo pipefail
mkdir -p logs

# module load anaconda    # adjust to the cluster's module names
# conda activate partiq-llm

# One 96 GB (RTX PRO 6000) or 141 GB (H200) GPU fits a ~30B-parameter model in
# bf16 with room for KV cache. Start smaller (7–14B) while debugging.
MODEL=${MODEL:-Qwen/Qwen3-14B}
PORT=${PORT:-8001}

# If compute nodes have no internet, download the weights on the login node first:
#   huggingface-cli download $MODEL
export HF_HUB_OFFLINE=${HF_HUB_OFFLINE:-0}

echo "Serving $MODEL on $(hostname):$PORT"
vllm serve "$MODEL" \
  --host 0.0.0.0 \
  --port "$PORT" \
  --max-model-len 16384 \
  --gpu-memory-utilization 0.90
