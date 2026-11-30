#!/bin/sh
set -eu

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    printf 'Usage: %s USER@CARDPUTER DESTINATION [REMOTE_RECORDINGS_DIR]\n' "$0" >&2
    exit 2
fi

cardputer=$1
destination=$2
remote_directory=${3:-.local/share/transcribezero/recordings}
case "$cardputer" in
    ''|-*|*/*|*[[:space:]]*) printf 'Enter a valid SSH host or user@host.\n' >&2; exit 2 ;;
esac

umask 077
mkdir -p -- "$destination"
# Completed WAV and text files appear atomically on the Zero.
rsync -rt --rsh=ssh --protect-args --ignore-existing --omit-dir-times --chmod=F600 \
    --exclude='*/' --include='/*.wav' --include='/*.txt' --exclude='*' \
    -- "$cardputer:${remote_directory%/}/" "$destination/"
printf 'Export folder: %s\n' "$destination"
