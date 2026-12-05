#!/usr/bin/env bash
set -e

cd "$(dirname "$0")/.."

python -m pip install --upgrade pip \
  -i https://pypi.tuna.tsinghua.edu.cn/simple \
  --trusted-host pypi.tuna.tsinghua.edu.cn

python -m pip install --no-cache-dir \
  -i https://pypi.tuna.tsinghua.edu.cn/simple \
  --trusted-host pypi.tuna.tsinghua.edu.cn \
  -r requirements.txt

echo "HealthLens Agent 核心依赖安装完成。"

