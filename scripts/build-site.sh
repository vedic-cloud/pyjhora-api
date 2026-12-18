#!/bin/sh
# Build the published API site: docs and the OpenAPI spec, per release and for main.
#
#   site/
#     index.html              docs for the latest release (or main, before the first release)
#     openapi.yaml|json       spec of the latest release: the stable URL for client generation
#     v/<version>/            docs and spec of every release tag (vX.Y.Z)
#     main/                   docs and spec from the current checkout
#     versions.json           {"latest": "X.Y.Z" | null, "versions": [...]}
#
# Usage: scripts/build-site.sh [output_dir]       (default: ./site)
# Needs git history with tags. Set REDOCLY to override the Redocly CLI command, e.g.
#   REDOCLY="docker run --rm -v $PWD:/w -w /w redocly/cli:2.96.0" scripts/build-site.sh
set -eu

OUT="${1:-site}"
REDOCLY="${REDOCLY:-npx --yes @redocly/cli@2.96.0}"
SPEC=spec/openapi.yaml
WORK=".site-build"

rm -rf "$OUT" "$WORK"
mkdir -p "$OUT" "$WORK"

# render <spec file> <target dir> <title>
render() {
  mkdir -p "$2"
  $REDOCLY bundle "$1" -o "$2/openapi.yaml" >/dev/null
  $REDOCLY bundle "$1" -o "$2/openapi.json" >/dev/null
  $REDOCLY build-docs "$1" -o "$2/index.html" --title "$3" >/dev/null
}

spec_version() {
  python3 -c "import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))['info']['version'])" "$1"
}

# Current checkout -> /main
render "$SPEC" "$OUT/main" "PyJHora API (main)"
echo "built main ($(spec_version "$SPEC"))"

# Every release tag that contains the spec -> /v/<version>
versions=""
latest=""
for tag in $(git tag --list 'v*' --sort=-v:refname); do
  if ! git cat-file -e "$tag:$SPEC" 2>/dev/null; then
    continue
  fi
  version="${tag#v}"
  mkdir -p "$WORK/$version"
  git show "$tag:$SPEC" > "$WORK/$version/openapi.yaml"
  render "$WORK/$version/openapi.yaml" "$OUT/v/$version" "PyJHora API $version"
  versions="$versions \"$version\","
  [ -z "$latest" ] && latest="$version"
  echo "built $tag"
done

# Site root = latest release, or main before the first release.
if [ -n "$latest" ]; then
  cp "$OUT/v/$latest/index.html" "$OUT/v/$latest/openapi.yaml" "$OUT/v/$latest/openapi.json" "$OUT/"
  latest_json="\"$latest\""
else
  cp "$OUT/main/index.html" "$OUT/main/openapi.yaml" "$OUT/main/openapi.json" "$OUT/"
  latest_json="null"
fi

printf '{"latest": %s, "versions": [%s]}\n' "$latest_json" "$(echo "$versions" | sed 's/,$//; s/^ //')" > "$OUT/versions.json"
touch "$OUT/.nojekyll"
rm -rf "$WORK"
echo "site ready in $OUT (latest release: ${latest:-none})"
