#!/usr/bin/env bash
# Mint the private Langfuse's secrets, once (deploy/langfuse/README.md):
#
#   deploy/langfuse/init.sh
#
# Writes two files in secrets/ (mode 600), and never overwrites either:
#
#   secrets/langfuse.env       every Langfuse service's settings: the database,
#                              ClickHouse, Redis and MinIO passwords, the
#                              encryption keys, and the first org, project,
#                              project keys and sign-in user (Langfuse creates
#                              them on its first boot, headless).
#   secrets/langfuse-otlp.env  LANGFUSE_OTLP_AUTH alone, for the otel-collector,
#                              the one container that sends to Langfuse.
#
# Prints the sign-in email and where the password is; never the password.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
secrets="${TEENY_SECRETS:-$root/secrets}"
env_file="$secrets/langfuse.env"
otlp_file="$secrets/langfuse-otlp.env"

[ -d "$secrets" ] || { echo "no $secrets directory" >&2; exit 1; }
# -L as well as -e: a dangling link is not "nothing there" -- writing to it
# would mint the secrets at the link's target, outside secrets/, instead of
# refusing like an existing file does.
if [ -e "$env_file" ] || [ -L "$env_file" ] || [ -e "$otlp_file" ] || [ -L "$otlp_file" ]; then
  # A run forcibly stopped after linking but before its EXIT trap ran
  # leaves the hidden staging names as extra hard links to the minted
  # pair. Remove a staging name only when it is the same file as a final
  # one (-ef), so credential bytes never linger under a second name and
  # an unrelated file is never touched.
  # Skip the cleanup entirely when either final is a symlink: -ef follows
  # the link, so a final pointing at a staging-pattern name would make its
  # backing file look like an initializer-owned alias and delete the only
  # copy of the credentials, leaving the link dangling. A symlinked final
  # is refused untouched, exactly as before the alias cleanup existed;
  # alias cleanup still runs when both finals are regular files.
  if [ ! -L "$env_file" ] && [ ! -L "$otlp_file" ]; then
    # Same inode alone does not prove the initializer made the second
    # name: after a normal finish an operator hard link matching the
    # staging pattern is also -ef a final. A run killed after linking
    # leaves the staging alias of BOTH finals (or of the one final it
    # reached), so collect the matching-pattern aliases first and only
    # remove them as that leftover set: both alias kinds when both
    # finals exist, the single kind when only its final does. A lone
    # staging-pattern hard link beside a complete pair is preserved.
    # Staging-pattern symlinks stay operator-owned and are skipped.
    env_aliases=()
    otlp_aliases=()
    for staging in "$secrets"/.langfuse.env.*; do
      [ ! -L "$staging" ] && [ -f "$staging" ] && [ "$staging" -ef "$env_file" ] && env_aliases+=("$staging")
    done
    for staging in "$secrets"/.langfuse-otlp.env.*; do
      [ ! -L "$staging" ] && [ -f "$staging" ] && [ "$staging" -ef "$otlp_file" ] && otlp_aliases+=("$staging")
    done
    if [ -f "$env_file" ] && [ -f "$otlp_file" ]; then
      if [ "${#env_aliases[@]}" -gt 0 ] && [ "${#otlp_aliases[@]}" -gt 0 ]; then
        rm -f "${env_aliases[@]}" "${otlp_aliases[@]}"
      fi
    elif [ -f "$env_file" ]; then
      [ "${#env_aliases[@]}" -eq 0 ] || rm -f "${env_aliases[@]}"
    elif [ -f "$otlp_file" ]; then
      [ "${#otlp_aliases[@]}" -eq 0 ] || rm -f "${otlp_aliases[@]}"
    fi
  fi
  echo "$env_file or $otlp_file already exists; leaving both alone" >&2
  exit 1
fi

hex() { python3 -c 'import secrets, sys; print(secrets.token_hex(int(sys.argv[1])))' "$1"; }
pg_password="$(hex 24)"
public_key="pk-lf-$(hex 16)"
secret_key="sk-lf-$(hex 24)"
minio_password="$(hex 24)"
user_email="teeny@langfuse.local"

umask 077
# Mint into temporary files in secrets/ first, then link both into place:
# a failure partway (or a file appearing meanwhile) must not leave half the
# pair behind, which the refusal above would then keep forever. ln refuses
# to replace an existing destination, so linking cannot overwrite either;
# -T keeps a destination that became a directory (or a link to one) after the
# refusal above from silently receiving the link inside it instead.
env_tmp="$(mktemp "$secrets/.langfuse.env.XXXXXX")"
otlp_tmp="$(mktemp "$secrets/.langfuse-otlp.env.XXXXXX")"
trap 'rm -f "$env_tmp" "$otlp_tmp"' EXIT
cat >"$env_tmp" <<EOF
# The private Langfuse (deploy/langfuse/README.md). Minted by deploy/langfuse/init.sh.
POSTGRES_USER=langfuse
POSTGRES_PASSWORD=$pg_password
POSTGRES_DB=langfuse
DATABASE_URL=postgresql://langfuse:$pg_password@langfuse-postgres:5432/langfuse
CLICKHOUSE_USER=langfuse
CLICKHOUSE_PASSWORD=$(hex 24)
REDIS_AUTH=$(hex 24)
MINIO_ROOT_USER=langfuse
MINIO_ROOT_PASSWORD=$minio_password
LANGFUSE_S3_EVENT_UPLOAD_ACCESS_KEY_ID=langfuse
LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY=$minio_password
LANGFUSE_S3_MEDIA_UPLOAD_ACCESS_KEY_ID=langfuse
LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY=$minio_password
SALT=$(hex 32)
ENCRYPTION_KEY=$(hex 32)
NEXTAUTH_SECRET=$(hex 32)
LANGFUSE_INIT_ORG_ID=teeny
LANGFUSE_INIT_ORG_NAME=Teeny
LANGFUSE_INIT_PROJECT_ID=teeny-turns
LANGFUSE_INIT_PROJECT_NAME=turns
LANGFUSE_INIT_PROJECT_PUBLIC_KEY=$public_key
LANGFUSE_INIT_PROJECT_SECRET_KEY=$secret_key
LANGFUSE_INIT_USER_EMAIL=$user_email
LANGFUSE_INIT_USER_NAME=Teeny
LANGFUSE_INIT_USER_PASSWORD=$(hex 16)
EOF
printf 'LANGFUSE_OTLP_AUTH=%s\n' "$(printf '%s:%s' "$public_key" "$secret_key" | base64 -w0)" >"$otlp_tmp"
chmod 600 "$env_tmp" "$otlp_tmp"
ln -T "$env_tmp" "$env_file"
if ! ln -T "$otlp_tmp" "$otlp_file"; then
  rm -f "$env_file"
  echo "could not write $otlp_file; leaving neither file behind" >&2
  exit 1
fi

echo "wrote $env_file and $otlp_file"
echo "sign in as $user_email; the password is LANGFUSE_INIT_USER_PASSWORD in $env_file"
