# Usage: cli_check.sh <python> : dry run, copy and re-run with the installed oeleo, in an empty folder.
set -eu
py=$1; w=$(mktemp -d); cd "$w"; mkdir from to; echo a > from/a.res; echo b > from/b.res; echo c > from/c.txt
export OELEO_BASE_DIR_FROM=from OELEO_BASE_DIR_TO=to OELEO_DB_NAME=x.db OELEO_FILTER_EXTENSION=.res
"$py" -m oeleo.cli run --dry-run; test -z "$(ls to)"; test ! -e x.db
"$py" -m oeleo.cli run; test "$(ls to | tr '\n' ' ')" = "a.res b.res "; diff from/a.res to/a.res
"$py" -m oeleo.cli run; "$py" -m oeleo.cli dump-db --format csv | grep -c '\.res' | grep -qx "2"
"$py" -c "import oeleo, sys; print('ok cli', sys.version.split()[0], sys.platform, oeleo.__file__)"
