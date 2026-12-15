#!/bin/bash
# Taraga 로컬 실행. Finder에서 더블클릭하거나 터미널에서 ./start.command 로 실행한다.
set -euo pipefail
cd "$(dirname "$0")"

# Apple 칩 맥에서는 항상 arm64로 실행한다. Rosetta(x86_64)와 섞이면 설치한 패키지를 불러오지 못한다.
if [ "$(uname -m)" = "x86_64" ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = "1" ]; then
  exec arch -arm64 /bin/bash "./$(basename "$0")" "$@"
fi

PYTHON=""
for candidate in python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    PYTHON="$candidate"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  echo "Python 3.11 이상이 필요합니다. https://www.python.org/downloads/ 에서 설치해주세요."
  exit 1
fi

STAMP=.venv/.installed
wanted() {
  .venv/bin/python -c 'import platform; print(platform.python_version(), platform.machine())' && cat requirements-terminal.txt
}
# 파이썬 버전, 칩 종류, 패키지 목록 중 하나라도 바뀌거나 패키지를 불러오지 못하면 새로 설치한다.
if ! [ -f "$STAMP" ] || ! [ "$(wanted 2>/dev/null)" = "$(cat "$STAMP")" ] || ! .venv/bin/python -c 'import pandas, pydantic_core' 2>/dev/null; then
  echo "필요한 패키지를 설치합니다. 1~2분 걸립니다."
  "$PYTHON" -m venv --clear .venv
  .venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements-terminal.txt
  wanted > "$STAMP"
fi

exec .venv/bin/python -m terminal "$@"
