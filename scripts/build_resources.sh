#!/usr/bin/env bash
# Rebuild the bundled search index and copy the documents (as PDFs) into the app, then check
# that the questions officials ask still find their answers. Stops with an error if they don't.
#   scripts/build_resources.sh                 # ingest/library/documents/ (private submodule),
#                                              # else ingest/documents/ (your own downloads)
#   scripts/build_resources.sh ~/some/folder   # or another folder of PDF/PPTX/PPT files
# Slide decks need LibreOffice (brew install --cask libreoffice); scanned PDFs are
# made searchable when ocrmypdf is installed (brew install ocrmypdf).
set -euo pipefail
cd "$(dirname "$0")/.."

# Install the Python packages only when they are missing: Homebrew's Python refuses a plain
# "pip install", and there is nothing to install on the second run anyway.
if ! python3 -c "import pypdf, yaml" 2>/dev/null; then
  python3 -m pip install --quiet -r ingest/requirements.txt || {
    echo "Could not install the Python packages. Create a virtual environment first:" >&2
    echo "  python3 -m venv .venv && source .venv/bin/activate && pip install -r ingest/requirements.txt" >&2
    exit 1
  }
fi

if [ $# -gt 0 ]; then
  python3 ingest/build_index.py --docs "$1"
else
  python3 ingest/build_index.py
fi

# The retrieval check exits 1 when any graded question misses, which stops this script.
checks=()
[ -f ingest/library/eval/study_guide_questions.yaml ] && checks+=(--study-guides)
python3 ingest/eval/eval_retrieval.py --db App/Resources/rulebook.sqlite ${checks[@]+"${checks[@]}"}
