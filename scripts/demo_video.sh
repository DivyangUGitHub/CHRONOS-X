#!/usr/bin/env bash
# Records the product tour into docs/demo against a stack that already ran the desktop journeys:
#   KEEP=1 PORT=8010 bash scripts/e2e.sh --project=desktop && PORT=8010 bash scripts/demo_video.sh
# ffmpeg comes from a throwaway uv environment and is not a project dependency.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8010}" UV="$(command -v uv || ls .tools/{bin,Scripts}/uv* 2>/dev/null | head -1)"
RAW="data/e2e/tour.webm"
(cd apps/web && CHRONOS_VIDEO="../../$RAW" CHRONOS_BASE_URL="http://127.0.0.1:$PORT" \
  CHRONOS_DATA_DIR="$PWD/../../data/e2e/$PORT" npx playwright test demo-video --project=desktop --output test-results/tour)
FFMPEG="$("$UV" run --no-project --with imageio-ffmpeg python -c 'import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())')"
mkdir -p docs/demo
"$FFMPEG" -y -v error -i "$RAW" -c:v libx264 -preset slow -crf 24 -pix_fmt yuv420p -movflags +faststart -an docs/demo/chronos-x-tour.mp4
# README preview: the sign-in page, the idea, the range, the quantity following the cost. Adjust the seconds if the tour changes.
"$FFMPEG" -y -v error -i docs/demo/chronos-x-tour.mp4 -filter_complex "[0:v]select='between(t,5.5,9.5)+between(t,15.5,17.5)+between(t,75.5,78)+between(t,88,95)',\
setpts=N/FRAME_RATE/TB,fps=8,scale=860:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=200[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" docs/demo/chronos-x-tour.gif
ls -l docs/demo
