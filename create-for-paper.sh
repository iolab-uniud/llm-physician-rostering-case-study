#!/usr/bin/env bash
# Generate the LaTeX files for the paper from the workspace data.
# Usage: ./create-for-paper.sh
set -euo pipefail

cd "$(dirname "$0")"          # run from the repository root, wherever it is called from
OUT="generated-latex"
mkdir -p "$OUT"
# start clean: the keys of a script that is no longer run must not reach values.tex
rm -f "$OUT"/keys-*.tex "$OUT"/macro-*.tex "$OUT/values-compat.tex" "$OUT/values-map.tsv"

generate() {                  # generate <script> <option> <file>: write to a temporary file, then replace
    local tmp
    tmp="$(mktemp)"
    uv run "scripts/$1" "$2" > "$tmp"
    chmod 644 "$tmp"          # mktemp creates it readable by the owner only
    mv "$tmp" "$OUT/$3"
    echo "written $OUT/$3"
}

generate counts.py --latex   tab-context.tex
generate counts.py --macros  keys-context.tex
generate counts.py --batches tab-batches.tex
generate usage.py  --macros  keys-usage.tex
generate tools.py  --macros  keys-tools.tex
generate rules.py  --macros  keys-rules.tex
generate rules.py  --latex   tab-translation.tex
generate quotes.py --macros  keys-quotes.tex
generate asp.py    --macros  keys-asp.tex
generate asp.py    --latex   tab-asp.tex
generate asp.py    --programs tab-programs.tex
generate differential.py --macros keys-differential.tex
# the keys above merged in values.tex (read with \val{key} from values.sty)
uv run scripts/values.py "$OUT"
cp scripts/values.sty "$OUT/values.sty"
echo "written $OUT/values.sty"
