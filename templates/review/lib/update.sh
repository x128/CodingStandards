#!/usr/bin/env bash
#
# The update is ../../../update.sh, at the root of the standards. The update.sh of the
# revisions that kept it here hands over to this path once it has moved the standards.
exec "$(dirname "${BASH_SOURCE[0]}")/../../../update.sh" "$@"
