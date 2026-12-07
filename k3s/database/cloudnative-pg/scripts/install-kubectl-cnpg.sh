#!/usr/bin/env bash
# Installs the official kubectl-cnpg plugin pinned to the running operator
# version and the release checksum. Any mismatch fails closed.
set -euo pipefail

VERSION="1.30.1"
ARCHIVE="kubectl-cnpg_${VERSION}_linux_x86_64.tar.gz"
SHA256="784bc46f176b24a150d5de84d0691f10ff613b59456af86b1a4868e1bacb9953"
URL="https://github.com/cloudnative-pg/cloudnative-pg/releases/download/v${VERSION}/${ARCHIVE}"
DEST="${1:-/usr/local/bin}"

work="$(mktemp -d)"
trap 'rm -rf -- "${work}"' EXIT
wget -q -O "${work}/${ARCHIVE}" "${URL}" || { echo "Could not download ${ARCHIVE}." >&2; exit 1; }
echo "${SHA256}  ${work}/${ARCHIVE}" | sha256sum -c - >/dev/null || { echo "kubectl-cnpg checksum mismatch." >&2; exit 1; }
tar -xzf "${work}/${ARCHIVE}" -C "${work}" kubectl-cnpg
install -m 0755 "${work}/kubectl-cnpg" "${DEST}/kubectl-cnpg"
"${DEST}/kubectl-cnpg" version | grep -q "Version:${VERSION} " || { echo "kubectl-cnpg is not ${VERSION}." >&2; exit 1; }
echo "kubectl-cnpg ${VERSION} installed (sha256 verified)."
