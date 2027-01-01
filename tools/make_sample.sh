#!/usr/bin/env bash
# Make a one-minute sample episode with the macOS voice. No downloads, no private footage.
# Usage: make_sample.sh /path/to/sample-episode.mp4
set -euo pipefail
out="${1:?Give a path for the sample, for example: ~/Desktop/sample-episode.mp4}"
[[ -e "$out" ]] && { echo "Already exists, left alone: $out" >&2; exit 1; }
command -v say >/dev/null || { echo "This script needs the macOS 'say' command." >&2; exit 1; }
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
# The seven-second silence after the permit question is the moment a good editor should protect.
say -o "$work/voice.aiff" "Welcome back. Tonight we are framing a wall. First, check that your plates are straight. [[slnc 900]]
Then my neighbor's goose walked in, looked at the level, and honked. I said, excuse me, do you have a permit? [[slnc 7000]]
The goose checked the stud spacing. Sixteen inches on center. It was correct. So now the goose is the foreman. I answer to the goose. [[slnc 900]]
Back to the wall. Nail the bottom plate every sixteen inches. Measure twice, and cut once. Everybody knows that one. [[slnc 900]]
Here is the thing nobody tells you. A house is a drum. It remembers every hammer. If you rush the frame, you will hear it in the winter, every single night. [[slnc 900]]
That is all for tonight. Go outside and look at a tree."
ffmpeg -nostdin -v error -i "$work/voice.aiff" -f lavfi -i "testsrc2=s=1280x720:r=24" \
  -map 1:v -map 0:a -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac -shortest "$out"
echo "Sample ready: $out"
