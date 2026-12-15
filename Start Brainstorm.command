#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:$HOME/.local/bin:/usr/local/bin:$PATH"
unset ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY GOOGLE_API_KEY
for py in python3 python3.14 python3.13 python3.12 python3.11 /Library/Frameworks/Python.framework/Versions/3.*/bin/python3; do
    if command -v "$py" >/dev/null && "$py" -E -s -c 'import sys;sys.exit(sys.version_info < (3,11))'; then
        exec "$py" -B -E -s brainstorm.py "$@"
    fi
done
echo "Install Python 3.11 or newer and try again. 请先安装 Python 3.11 或更高版本。"
exit 1
