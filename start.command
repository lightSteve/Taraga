#!/bin/bash
# Taraga 로컬 실행. Finder에서 더블클릭하거나 터미널에서 ./start.command 로 실행한다.
set -euo pipefail
cd "$(dirname "$0")"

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
if ! [ -x .venv/bin/python ] || ! .venv/bin/python -c '' 2>/dev/null; then
  echo "처음 실행이라 준비 중입니다. 1~2분 걸립니다."
  "$PYTHON" -m venv --clear .venv
fi
if ! cmp -s requirements-terminal.txt "$STAMP"; then
  .venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements-terminal.txt
  cp requirements-terminal.txt "$STAMP"
fi

exec .venv/bin/python -m terminal "$@"
