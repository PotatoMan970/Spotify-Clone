#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
cat components/MainSceneLogic.brs tests/logic_test.brs > /tmp/musify_roku_logic_test.brs
npx --yes brs /tmp/musify_roku_logic_test.brs
