#!/usr/bin/env bash
set +x
set -eu
umask 077

fail() { echo "$1" >&2; exit 1; }

file=${PLANTRACE_OPENAI_KEY_FILE:-$HOME/.config/plantrace/openai_api_key}
[[ $file == /* ]] || fail "Use an absolute key file path outside the repository."
[[ ! -e $file && ! -L $file ]] || fail "Key file already exists. Refusing to overwrite it."
[[ -t 0 ]] || fail "Run make setup-ai in an interactive terminal."
dir=$(dirname "$file")
mkdir -p "$dir"
case "$(cd "$dir" && pwd -P)/" in
    "$(pwd -P)/"*) fail "Keep the key file outside the repository." ;;
esac

IFS= read -r -s -p "OpenAI API key (hidden): " key
printf '\n'
[[ $key =~ [^[:space:]] ]] || fail "No key supplied."
set -C
printf '%s\n' "$key" > "$file"
echo "Key saved. Run make hosted to enable hosted insights."
