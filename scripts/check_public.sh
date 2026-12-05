#!/usr/bin/env bash
# Fails if this (public) repository tracks anything that must stay in the private library:
# the reference documents, text copied from them, built indexes, or unexpectedly large files.
# Run it before every commit:  scripts/check_public.sh
set -euo pipefail
cd "$(dirname "$0")/.."

status=0
count=0
fail() { echo "check_public: $1" >&2; status=1; }

# The synthetic search index the Swift tests use (built by ingest/make_fixture.py).
fixture="Packages/RulebookKit/Tests/RulebookKitTests/Fixtures/sample.sqlite"

# Staged and committed files (the submodule itself is a link, not its contents). The list is
# NUL-separated: git quotes names with accents or spaces otherwise, and "R\303\250glement.pdf"
# would slip past a check for ".pdf" at the end of the line.
while IFS= read -r -d '' f; do
  count=$((count + 1))
  lower=$(printf '%s' "$f" | tr '[:upper:]' '[:lower:]')

  # Reference documents, in any format they are published or saved in.
  case "$lower" in
    *.pdf | *.ppt | *.pptx | *.pps | *.ppsx | *.pot | *.potx | *.doc | *.docx | *.docm | *.dot | *.dotx | \
    *.rtf | *.odt | *.odp | *.ods | *.xls | *.xlsx | *.xlsm | *.key | *.pages | *.numbers | *.epub)
      fail "document file tracked: $f" ;;
  esac

  # A built index holds the full text of every document.
  case "$lower" in
    *.sqlite | *.sqlite3 | *.db)
      [ "$f" = "$fixture" ] || fail "search index tracked: $f (only the test fixture belongs here)" ;;
  esac

  # Text copied from the documents.
  case "$f" in
    study_guide_questions.yaml | */study_guide_questions.yaml | ingest/supplements/* | ingest/documents/*)
      fail "private library file tracked: $f (it belongs in ingest/library/)" ;;
    App/Resources/Embeddings/*.bin)
      fail "search embeddings tracked: $f (built from the documents by scripts/build_resources.sh)" ;;
  esac

  # Anything big is suspicious (rendered pages, built indexes, model weights).
  if [ -f "$f" ]; then
    size=$(wc -c <"$f" | tr -d ' ')
    [ "$size" -le 5000000 ] || fail "file over 5 MB: $f ($size bytes)"
  fi
done < <(git ls-files --cached -z)

[ $status -eq 0 ] && echo "check_public: OK ($count files)"
exit $status
