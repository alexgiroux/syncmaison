# Traductions des scripts d'installation (sourcé par les autres scripts).
# Le texte français sert de clé : langues/<code>.tsv = « français<TAB>traduction » (une ligne par texte,
# %s = une partie qui change). Langue : $SM_LANGUE, sinon celle du système.
_SM_LANGUES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/langues"
if [ -z "${SM_LANGUE:-}" ]; then
  SM_LANGUE="${LANGUAGE:-${LC_ALL:-${LC_MESSAGES:-${LANG:-fr}}}}"
  SM_LANGUE="${SM_LANGUE%%[_.:@]*}"
fi
export SM_LANGUE
t() {  # t "texte français %s" valeur… : affiche la traduction
  local f="$1"; shift
  if [ "$SM_LANGUE" != fr ] && [ -f "$_SM_LANGUES/$SM_LANGUE.tsv" ]; then
    local tr
    tr=$(K="$f" awk -F'\t' '$1 == ENVIRON["K"] { print $2; exit }' "$_SM_LANGUES/$SM_LANGUE.tsv")
    [ -n "$tr" ] && f="$tr"
  fi
  # shellcheck disable=SC2059
  printf -- "$f" "$@"
}
