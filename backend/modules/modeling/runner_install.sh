#!/usr/bin/env bash
# Installs or upgrades the Lodge GPU runner on a Linux machine with systemd.
#
#   curl -fsSL https://lodge.example.com/api/model-runners/install.sh \
#     | sudo bash -s -- --url https://lodge.example.com --label gpu-5090
#
# The runner token is read from the terminal (or from --token-file); it is
# never accepted as a command-line argument. Run again with the same options to
# upgrade the runner or install a replacement token. --uninstall removes it.
set -euo pipefail

SERVICE=lodge-runner
RUNNER_USER=lodge-runner
# Code and its environment are root-owned so the runner user cannot change them.
INSTALL_DIR=/opt/lodge-runner
APP_DIR="$INSTALL_DIR/app"
VENV_DIR="$INSTALL_DIR/venv"
HOME_DIR=/var/lib/lodge-runner
WORK_DIR="$HOME_DIR/work"
CONFIG_DIR=/etc/lodge-runner
TOKEN_FILE="$CONFIG_DIR/token"
DEFAULT_MODEL_VENV=/opt/lodge-models/venv
UNIT_FILE="/etc/systemd/system/$SERVICE.service"
LABEL_PATTERN='^[a-z0-9][a-z0-9_.-]{0,63}$'
TOKEN_PATTERN='^lmr_[0-9a-f]{48}$'
# Scheme and host[:port] only; ']' leads the bracket so IPv6 literals match.
ORIGIN_PATTERN='^https?://[][A-Za-z0-9.:-]+$'

url=""
labels=()
model_python=""
token_source=""
inference_config=""
gpu_lock_file=""
uninstall=0

say() { printf '==> %s\n' "$*"; }
fail() { printf 'lodge-runner install: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'USAGE'
Usage: install.sh --url ORIGIN --label LABEL [--label LABEL ...]
                  [--model-python PATH] [--token-file PATH]
                  [--inference-config PATH] [--gpu-lock-file PATH]
       install.sh --uninstall

  --url           Lodge address, for example https://lodge.example.com
  --label         Runner label from Lodge (repeat for each label)
  --model-python  Python that runs your models (default: a new environment
                  at /opt/lodge-models/venv)
  --token-file    File holding the runner token (default: ask on the terminal)
  --inference-config  Reviewed local model service configuration
  --gpu-lock-file Shared lock used by local inference and training
  --uninstall     Stop the runner and remove it, its token, and its files
USAGE
}

while (($#)); do
  case "$1" in
    --url) url="${2:-}"; shift 2 ;;
    --label) labels+=("${2:-}"); shift 2 ;;
    --model-python) model_python="${2:-}"; shift 2 ;;
    --token-file) token_source="${2:-}"; shift 2 ;;
    --inference-config) inference_config="${2:-}"; shift 2 ;;
    --gpu-lock-file) gpu_lock_file="${2:-}"; shift 2 ;;
    --uninstall) uninstall=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --token*) fail "the runner token is never accepted on the command line; paste it when asked or use --token-file" ;;
    *) usage >&2; fail "unknown option $1" ;;
  esac
done

[[ "$(uname -s)" == Linux ]] || fail "the runner installs on Linux only"
[[ "$(id -u)" == 0 ]] || fail "run with sudo: the installer creates a system user and a service"
command -v systemctl >/dev/null || fail "systemd is required (systemctl was not found)"

if ((uninstall)); then
  say "Stopping and removing the Lodge runner"
  systemctl disable --now "$SERVICE" 2>/dev/null || true
  rm -f "$UNIT_FILE"
  systemctl daemon-reload
  rm -rf "$CONFIG_DIR" "$INSTALL_DIR" "$HOME_DIR"
  if id "$RUNNER_USER" >/dev/null 2>&1; then
    userdel "$RUNNER_USER"
  fi
  say "Removed. The model environment at $DEFAULT_MODEL_VENV was left in place."
  say "Disable the runner in Lodge under Admin > Model compute so its token stops working."
  exit 0
fi

[[ -n "$url" ]] || { usage >&2; fail "--url is required"; }
((${#labels[@]})) || { usage >&2; fail "at least one --label is required"; }
for label in "${labels[@]}"; do
  [[ "$label" =~ $LABEL_PATTERN ]] || fail "invalid label '$label'"
done
validate_config_path() {
  [[ -z "$1" || "$1" =~ ^/[A-Za-z0-9/._+-]+$ ]] ||
    fail "inference and GPU lock paths must be absolute and contain no spaces or shell characters"
  [[ "/$1/" != */../* ]] || fail "inference and GPU lock paths cannot contain '..'"
}
validate_config_path "$inference_config"
validate_config_path "$gpu_lock_file"
[[ -z "$inference_config" || -f "$inference_config" ]] || fail "inference configuration not found"
for cmd in curl tar sha256sum; do
  command -v "$cmd" >/dev/null || fail "$cmd is required"
done

url="${url%/}"
case "$url" in
  https://*) curl_proto="=https" ;;
  http://localhost|http://localhost:*|http://127.0.0.1|http://127.0.0.1:*|http://\[::1\]|http://\[::1\]:*)
    curl_proto="=http" ;;
  *) fail "--url must be an https address (plain http only for localhost)" ;;
esac
[[ "$url" =~ $ORIGIN_PATTERN ]] || fail "--url must be the Lodge address only, with no path"

find_python() {
  local candidate
  for candidate in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null &&
      "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      command -v "$candidate"
      return 0
    fi
  done
  return 1
}
python_bin="$(find_python)" || fail "Python 3.11 or later is required (for example: apt install python3.12 python3.12-venv)"
"$python_bin" -c 'import venv, ensurepip' 2>/dev/null ||
  fail "$python_bin cannot create environments; install its venv package (for example: apt install python3-venv)"

if [[ -n "$model_python" ]]; then
  [[ -x "$model_python" ]] || fail "--model-python $model_python is not an executable file"
  model_python="$(readlink -f "$model_python")"
  [[ "$model_python" =~ ^[A-Za-z0-9/._+-]+$ ]] || fail "--model-python path may not contain spaces or special characters"
fi

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
chmod 700 "$scratch"

# The token goes to curl through a header file, never through argv.
if [[ -n "$token_source" ]]; then
  [[ -r "$token_source" ]] || fail "cannot read --token-file $token_source"
  token="$(tr -d '[:space:]' <"$token_source")"
else
  [[ -r /dev/tty ]] || fail "no terminal to ask for the token on; pass --token-file"
  printf 'Paste the runner token from Lodge (input is hidden): ' >/dev/tty
  IFS= read -rs token </dev/tty
  printf '\n' >/dev/tty
  token="$(printf '%s' "$token" | tr -d '[:space:]')"
fi
[[ "$token" =~ $TOKEN_PATTERN ]] || fail "that is not a runner token (it starts with lmr_ followed by 48 characters)"
printf 'Authorization: Bearer %s\n' "$token" >"$scratch/auth-header"

say "Downloading the runner from $url"
status="$(curl -sS --proto "$curl_proto" --tlsv1.2 --retry 3 -H @"$scratch/auth-header" \
  -D "$scratch/headers" -o "$scratch/runner.tar.gz" -w '%{http_code}' \
  "$url/api/model-runners/host-package")" || fail "could not reach $url"
case "$status" in
  200) ;;
  401) fail "Lodge refused the token. Copy it again from Admin > Model compute, or replace the runner's token there." ;;
  *) fail "Lodge answered $status while downloading the runner" ;;
esac
expected="$(tr -d '\r' <"$scratch/headers" | awk -F': ' 'tolower($1) == "x-content-sha256" { print $2 }' | tail -n 1)"
actual="$(sha256sum "$scratch/runner.tar.gz" | cut -d' ' -f1)"
[[ -n "$expected" && "$expected" == "$actual" ]] || fail "the downloaded runner did not match its checksum; run the installer again"
version="$(tr -d '\r' <"$scratch/headers" | awk -F': ' 'tolower($1) == "x-lodge-runner-version" { print $2 }' | tail -n 1)"

if ! id "$RUNNER_USER" >/dev/null 2>&1; then
  say "Creating the $RUNNER_USER system user"
  useradd --system --home-dir "$HOME_DIR" --create-home --shell /usr/sbin/nologin "$RUNNER_USER"
fi
install -d -m 755 -o root -g root "$INSTALL_DIR"
install -d -m 750 -o "$RUNNER_USER" -g "$RUNNER_USER" "$HOME_DIR"
install -d -m 700 -o "$RUNNER_USER" -g "$RUNNER_USER" "$WORK_DIR"
# Root owns the directory so the unprivileged runner cannot replace a systemd
# environment file or redirect the installer's token/configuration writes.
install -d -m 750 -o root -g "$RUNNER_USER" "$CONFIG_DIR"
if [[ -z "$gpu_lock_file" && -f "$CONFIG_DIR/gpu-lock-path" ]]; then
  "$python_bin" - "$CONFIG_DIR/gpu-lock-path" <<'PY'
import os, stat, sys
info = os.lstat(sys.argv[1])
if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
    raise SystemExit('gpu-lock-path must be a root-owned regular file readable only by root')
PY
  gpu_lock_file="$(cat "$CONFIG_DIR/gpu-lock-path")"
fi
validate_config_path "$gpu_lock_file"
if [[ -n "$inference_config" || -f "$CONFIG_DIR/inference.json" ]]; then
  [[ -n "$gpu_lock_file" ]] || fail "--gpu-lock-file is required for standard model inference"
  [[ -s "$CONFIG_DIR/inference.env" ]] ||
    fail "create the protected $CONFIG_DIR/inference.env with the model service token first"
  "$python_bin" - "$CONFIG_DIR/inference.env" <<'PY'
import os, stat, sys
info = os.lstat(sys.argv[1])
if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
    raise SystemExit('inference.env must be a root-owned regular file readable only by root')
PY
fi
if [[ -n "$inference_config" ]]; then
  # The installer runs as root. Open only a regular file owned by the runner,
  # without following a last-component symlink, before copying it to /etc.
  "$python_bin" - "$inference_config" "$CONFIG_DIR/inference.json" \
    "$(id -u "$RUNNER_USER")" "$(id -g "$RUNNER_USER")" <<'PY'
import os, stat, sys
source, destination, uid, gid = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
with os.fdopen(fd, 'rb') as source_file:
    info = os.fstat(source_file.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_size > 1_048_576:
        raise SystemExit('inference configuration must be a small regular file owned by the runner')
    payload = source_file.read(1_048_577)
    if len(payload) > 1_048_576:
        raise SystemExit('inference configuration is too large')
temporary = destination + '.new'
fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, 'wb') as output:
    os.fchown(output.fileno(), uid, gid)
    output.write(payload)
os.replace(temporary, destination)
PY
elif [[ -f "$CONFIG_DIR/inference.json" ]]; then
  [[ ! -L "$CONFIG_DIR/inference.json" ]] || fail "saved inference configuration is a symlink"
  inference_config="$CONFIG_DIR/inference.json"
fi
if [[ -n "$gpu_lock_file" ]]; then
  lock_temp="$(mktemp "$CONFIG_DIR/.gpu-lock-path.XXXXXXXX")"
  printf '%s\n' "$gpu_lock_file" >"$lock_temp"
  mv -f "$lock_temp" "$CONFIG_DIR/gpu-lock-path"
fi
[[ -z "$inference_config" ]] || inference_config="$CONFIG_DIR/inference.json"
token_temp="$(mktemp "$CONFIG_DIR/.token.XXXXXXXX")"
printf '%s\n' "$token" >"$token_temp"
chown "$RUNNER_USER:$RUNNER_USER" "$token_temp"
mv -f "$token_temp" "$TOKEN_FILE"
unset token

say "Installing runner ${version:-host}"
rm -rf "$APP_DIR.new"
install -d -m 755 "$APP_DIR.new"
tar -xzf "$scratch/runner.tar.gz" -C "$APP_DIR.new" --no-same-owner --no-same-permissions
[[ -f "$APP_DIR.new/lodge_runner_host/__main__.py" ]] || fail "the downloaded runner is incomplete"
[[ -f "$APP_DIR.new/lodge_runner_host/standard_runtime.tar.gz" ]] || fail "the standard model runtime is missing"
tar -xzf "$APP_DIR.new/lodge_runner_host/standard_runtime.tar.gz" -C "$APP_DIR.new" \
  --no-same-owner --no-same-permissions
chmod -R u=rwX,go=rX "$APP_DIR.new"
if [[ ! -x "$VENV_DIR/bin/python" ]]; then
  "$python_bin" -m venv "$VENV_DIR"
fi
# Hash-pinned wheels only: nothing is built from source, so no package code runs as root at install time.
"$VENV_DIR/bin/python" -m pip install --quiet --disable-pip-version-check --no-input \
  --require-hashes --only-binary=:all: -r "$APP_DIR.new/lodge_runner_host/requirements.lock"
rm -rf "$APP_DIR.old"
if [[ -d "$APP_DIR" ]]; then mv "$APP_DIR" "$APP_DIR.old"; fi
mv "$APP_DIR.new" "$APP_DIR"
rm -rf "$APP_DIR.old"

if [[ -z "$model_python" ]]; then
  model_python="$DEFAULT_MODEL_VENV/bin/python"
  if [[ ! -x "$model_python" ]]; then
    say "Creating the model environment at $DEFAULT_MODEL_VENV"
    install -d -m 755 "$(dirname "$DEFAULT_MODEL_VENV")"
    "$python_bin" -m venv "$DEFAULT_MODEL_VENV"
    # Models write their results as Parquet, so the environment starts with the same pyarrow.
    awk '/^[^[:space:]]/ { keep = ($0 ~ /^(numpy|pyarrow)==/) } keep' \
      "$APP_DIR/lodge_runner_host/requirements.lock" >"$scratch/model-requirements"
    "$model_python" -m pip install --quiet --disable-pip-version-check --no-input \
      --require-hashes --only-binary=:all: -r "$scratch/model-requirements"
  fi
fi

exec_args="--url $url --token-file $TOKEN_FILE --workdir $WORK_DIR"
inference_env_directive=""
[[ -z "$inference_config" ]] || inference_env_directive="EnvironmentFile=$CONFIG_DIR/inference.env"
[[ -z "$inference_config" ]] || exec_args+=" --inference-config $inference_config"
[[ -z "$gpu_lock_file" ]] || exec_args+=" --gpu-lock-file $gpu_lock_file"
for label in "${labels[@]}"; do
  exec_args+=" --label $label --env $label=$model_python"
done

say "Writing the $SERVICE service"
cat >"$UNIT_FILE" <<UNIT
[Unit]
Description=Lodge self-hosted model runner
After=network-online.target
Wants=network-online.target

[Service]
User=$RUNNER_USER
Group=$RUNNER_USER
WorkingDirectory=$APP_DIR
$inference_env_directive
ExecStart=$VENV_DIR/bin/python -m lodge_runner_host $exec_args
Restart=always
RestartSec=5
# 2: invalid configuration, 3: Lodge refused the token. Restarting cannot fix either.
RestartPreventExitStatus=2 3
KillMode=mixed
TimeoutStopSec=60
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --quiet "$SERVICE"
systemctl restart "$SERVICE"

sleep 3
if systemctl is-active --quiet "$SERVICE"; then
  say "The runner is running. It shows as Online in Lodge under Admin > Model compute within a minute."
else
  journalctl -u "$SERVICE" -n 20 --no-pager >&2 || true
  fail "the runner did not stay running; the log above says why (full log: journalctl -u $SERVICE)"
fi
if [[ "$model_python" == "$DEFAULT_MODEL_VENV/bin/python" ]]; then
  say "Install the packages your models need into $DEFAULT_MODEL_VENV, for example:"
  say "  sudo $DEFAULT_MODEL_VENV/bin/pip install torch"
fi
