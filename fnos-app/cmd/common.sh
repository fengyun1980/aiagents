#!/bin/bash
# 生命周期脚本共用：路径推导、解释器探测、.env 读写
# 由 cmd/ 下各脚本 source 使用，不单独执行

APP_NAME="${TRIM_APPNAME:-agentsstock}"
APP_DEST="${TRIM_APPDEST:-/var/apps/${APP_NAME}/target}"
APP_VAR="${TRIM_PKGVAR:-/var/apps/${APP_NAME}/var}"
PORT="${TRIM_SERVICE_PORT:-8503}"
LOG_DIR="${APP_VAR}/logs"
ENV_FILE="${APP_VAR}/.env"
PID_FILE="${APP_VAR}/app.pid"
VENV_DIR="${APP_VAR}/venv"
PYLIBS="${APP_VAR}/pylibs"
CMD_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

die() {
    echo "$1" > "${TRIM_TEMP_LOGFILE:-/dev/stderr}"
    exit 1
}

find_python() {
    local c
    for c in python3.13 python3.12 python3.11 python3.10 python3 python3.9; do
        # pyenv 之类的 shim 会「存在但不可执行」，必须真正跑一次才认
        if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys' >/dev/null 2>&1; then
            command -v "$c"
            return 0
        fi
    done
    for c in /usr/local/apps/@appcenter/python312/bin/python3 /var/apps/python312/target/bin/python3; do
        if [ -x "$c" ] && "$c" -c 'import sys' >/dev/null 2>&1; then
            echo "$c"
            return 0
        fi
    done
    return 1
}

# 读取 .env 中已有值（不存在则输出空）；反转 put_env 的转义，保证多次改写幂等
env_get() {
    local key="$1"
    [ -f "$ENV_FILE" ] || return 0
    grep -E "^${key}=" "$ENV_FILE" 2>/dev/null | tail -n 1 | cut -d= -f2- \
        | sed -e 's/^"//' -e 's/"$//' -e 's/\\\\/\\/g' -e 's/\\"/"/g'
}

put_env() {
    local key="$1" val="${2:-}"
    val="${val//\\/\\\\}"
    val="${val//\"/\\\"}"
    printf '%s="%s"\n' "$key" "$val" >> "$ENV_FILE"
}

# 向导变量为空表示「保持原值」，便于配置向导做增量修改
write_env() {
    local old_deepseek old_orca old_nvidia old_model old_tushare old_iwencai
    old_deepseek=$(env_get DEEPSEEK_API_KEY)
    old_orca=$(env_get ORCAROUTER_API_KEY)
    old_nvidia=$(env_get NVIDIA_API_KEY)
    old_model=$(env_get DEFAULT_MODEL_NAME)
    old_tushare=$(env_get TUSHARE_TOKEN)
    old_iwencai=$(env_get IWENCAI_COOKIE)

    : > "$ENV_FILE"
    put_env DEEPSEEK_API_KEY "${wizard_deepseek_api_key:-$old_deepseek}"
    put_env DEEPSEEK_BASE_URL "https://api.deepseek.com/v1"
    put_env ORCAROUTER_API_KEY "${wizard_orcarouter_api_key:-$old_orca}"
    put_env NVIDIA_API_KEY "${wizard_nvidia_api_key:-$old_nvidia}"
    put_env DEFAULT_MODEL_NAME "$(resolve_model "${wizard_default_model_name:-$old_model}")"
    put_env TUSHARE_TOKEN "${wizard_tushare_token:-$old_tushare}"
    put_env IWENCAI_COOKIE "${wizard_iwencai_cookie:-$old_iwencai}"
    put_env TZ "Asia/Shanghai"
    chmod 600 "$ENV_FILE" 2>/dev/null || true
}

resolve_model() {
    local m="${1:-}"
    if [ -n "$m" ]; then
        echo "$m"
        return 0
    fi
    if [ -n "$(env_get ORCAROUTER_API_KEY)" ]; then
        echo "orcarouter/auto"
    else
        echo "deepseek-chat"
    fi
}

# 运行中的应用改完配置后平滑重启
restart_if_running() {
    if "$CMD_DIR/main" status >/dev/null 2>&1; then
        "$CMD_DIR/main" restart >/dev/null 2>&1 || true
    fi
}
