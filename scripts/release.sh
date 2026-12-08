#!/usr/bin/env bash
# Build ARC for iPhone/iPad and Mac and upload both to App Store Connect (TestFlight), in one go:
# pull, rebuild the library, next build number, archive, upload, then push the new build number.
#   scripts/release.sh          # next build of the current version
#   scripts/release.sh 1.1.0    # also set the version shown to testers
# Run it on the main branch with nothing uncommitted. It signs and uploads with the Apple account
# you are signed in to in Xcode (Settings → Accounts). To use an App Store Connect API key
# instead, set ASC_KEY_PATH (the .p8 file), ASC_KEY_ID and ASC_ISSUER_ID.
# See DISTRIBUTION.md for the one-time setup and for uploading by hand.
set -euo pipefail
cd "$(dirname "$0")/.."

project=AlpineRacingCompanion
out=build/release

fail() { echo "release: $*" >&2; exit 1; }

[ "$(uname)" = "Darwin" ] || fail "this needs a Mac with Xcode."
command -v xcodegen >/dev/null || fail "xcodegen is missing: brew install xcodegen"
[ -f App/Config/Local.xcconfig ] || fail "App/Config/Local.xcconfig is missing (DISTRIBUTION.md, step 1)."
[ "$(git branch --show-current)" = "main" ] || fail "switch to the main branch first: git checkout main"
git diff --quiet HEAD || fail "commit or stash your changes first (git status shows them)."

# The Python packages usually live in the project's virtual environment.
if [ -z "${VIRTUAL_ENV:-}" ] && [ -f .venv/bin/activate ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

# --rebase keeps the build-number commit of an earlier run that failed before it could push.
git pull --rebase --recurse-submodules
scripts/build_resources.sh
# Stop before the build number changes if iPhones would ignore the embeddings just computed
# (made with another Apple model than App/Config/ios-embedding-model.txt names).
python3 ingest/check_embeddings.py || fail "the search embeddings don't match the iPhone model; see above."
scripts/bump_build.sh "$@"
xcodegen generate

version=$(sed -nE 's/^ *MARKETING_VERSION: "([^"]+)".*/\1/p' project.yml)
build=$(sed -nE 's/^ *CURRENT_PROJECT_VERSION: "([0-9]+)".*/\1/p' project.yml)
# Committed before archiving, so a number is never reused even when an upload fails part-way.
git commit --quiet -m "Build $build" project.yml

auth=()
if [ -n "${ASC_KEY_PATH:-}" ]; then
  auth=(-authenticationKeyPath "$ASC_KEY_PATH" -authenticationKeyID "$ASC_KEY_ID"
        -authenticationKeyIssuerID "$ASC_ISSUER_ID")
fi

# Run one xcodebuild step with its output in a log file: the dependencies' shader code alone
# prints hundreds of harmless warning lines. On failure, show the errors and where the log is.
step() {
  local log="$out/$1.log"; shift
  if ! "$@" >"$log" 2>&1; then
    grep -E "error:|\*\* [A-Z]+ FAILED" "$log" | head -20 >&2 || true
    fail "stopped; the full output is in $log"
  fi
}

rm -rf "$out"
mkdir -p "$out"
for platform in iOS macOS; do
  archive="$out/ARC-$platform.xcarchive"
  echo "== $platform: archiving ARC $version ($build)"
  step "$platform-archive" xcodebuild archive -project "$project.xcodeproj" -scheme "$project" \
    -destination "generic/platform=$platform" -archivePath "$archive" \
    -allowProvisioningUpdates -skipMacroValidation -skipPackagePluginValidation \
    ${auth[@]+"${auth[@]}"}
  archived=$(/usr/libexec/PlistBuddy -c "Print :ApplicationProperties:CFBundleVersion" "$archive/Info.plist")
  [ "$archived" = "$build" ] || fail "the archive says build $archived, not $build; not uploading."
  echo "== $platform: uploading"
  step "$platform-upload" xcodebuild -exportArchive -archivePath "$archive" -exportPath "$out/$platform" \
    -exportOptionsPlist scripts/ExportOptions.plist -allowProvisioningUpdates \
    ${auth[@]+"${auth[@]}"}
done

git push --quiet
echo "Uploaded ARC $version ($build) for iPhone/iPad and Mac."
echo "The builds appear under TestFlight in App Store Connect in about 15 minutes; Apple emails you either way."
