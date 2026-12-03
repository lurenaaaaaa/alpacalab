#!/usr/bin/env bash
set -euo pipefail

cd /opt/papertool
version=${1:?provide release tag}
change=${2:?provide approved change ticket ID}
[[ $version =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ && $change =~ ^[a-zA-Z0-9_-]+$ ]]
exec 9>/opt/papertool/data/release.lock
flock -n 9

export PAPERTOOL_ENV_FILE=/etc/papertool.env
export PAPERTOOL_VERSION=$version
log=data/releases.tsv
old_commit=$(git rev-parse HEAD)
old_tag=$(git describe --exact-match --tags HEAD 2>/dev/null || true)
old_release=$(cat data/release.env 2>/dev/null || true)

record() {
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$change" "$version" "${target:-unknown}" "$1" "${old_tag:-none}" >> "$log"
}

recover() {
  record failed
  docker compose stop || true
  git checkout --detach "$old_commit" || { record rollback-failed; return; }
  if [[ -n $old_release ]]; then
    printf '%s\n' "$old_release" > data/release.env
    if systemctl restart papertool; then record rolled-back; else record rollback-failed; fi
  fi
}

git diff --quiet
git diff --cached --quiet
git fetch origin --tags
target=$(git rev-parse "refs/tags/$version^{commit}")
[[ $(git cat-file -t "refs/tags/$version") == tag ]]
trap recover ERR
record started
git checkout --detach "$target"
docker compose build
printf 'PAPERTOOL_VERSION=%s\n' "$version" > data/release.env
systemctl restart papertool
record deployed
trap - ERR
