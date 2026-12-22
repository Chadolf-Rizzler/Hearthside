# Sourced by install.sh and hearthside.sh, from the project's folder: the texts of setup/defaults/languages/*.json
# (`setup` section) before there is a Python to read them. One key per line there, no escapes in the keys used here.
hs_lang=$(printf %.2s "${LC_ALL:-${LC_MESSAGES:-${LANG:-en}}}")
if grep -q '"welcomed": *true' data/settings.json 2>/dev/null; then  # the language chosen in the page
  hs_lang=$(sed -n 's/^ *"speech_language": *"\([a-z]*\)".*/\1/p' data/settings.json)
fi
[ -f "setup/defaults/languages/$hs_lang.json" ] || hs_lang=en

say() { sed -n "s/^ *\"$1\": \"\(.*\)\",\{0,1\}\$/\1/p" "setup/defaults/languages/$hs_lang.json"; }

# problem KEY FIX AGAIN: what happened, the command that fixes it, what to run then
problem() { printf '  %s  %s\n      -> %s\n      %s %s\n' "$(say blocking)" "$(say "$1")" "$2" "$(say then)" "$3" >&2; }
