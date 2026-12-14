#!/bin/bash
# 构建飞牛 fnOS 原生应用安装包（使用官方 fnpack）
# 用法:
#   ./build.sh            # 无签名包，本地调试/手动安装用
#   FN_SIGN=1 ./build.sh  # 用 fnpack cert 导入的证书签名，用于上架
set -euo pipefail

PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
SRC_DIR="$(cd "$PKG_DIR/.." && pwd)"
FNPACK_VERSION="1.3.4"
TOOLS_DIR="$PKG_DIR/.tools"

read_manifest() {
    grep -E "^${1}=" "$PKG_DIR/manifest" | head -n 1 | cut -d= -f2- | tr -d '[:space:]'
}

APP_NAME="$(read_manifest appname)"
VERSION="$(read_manifest version)"
BUILD_DIR="$PKG_DIR/build"
STAGE="$BUILD_DIR/pkg"
OUT_FPK="$BUILD_DIR/${APP_NAME}-${VERSION}.fpk"

die() {
    echo "错误：$1" >&2
    exit 1
}

# fnpack：优先用 PATH 里的，其次用 .tools 缓存，最后按架构从官方下载
ensure_fnpack() {
    if command -v fnpack >/dev/null 2>&1; then
        command -v fnpack
        return 0
    fi
    local bin="$TOOLS_DIR/fnpack"
    if [ -x "$bin" ]; then
        echo "$bin"
        return 0
    fi
    local suffix
    case "$(uname -m)" in
        x86_64 | amd64) suffix="linux-amd64" ;;
        aarch64 | arm64 | armv8l) suffix="linux-arm" ;;
        *) return 1 ;;
    esac
    echo "==> 下载 fnpack ${FNPACK_VERSION} (${suffix})" >&2
    mkdir -p "$TOOLS_DIR"
    curl -fsSL -o "$bin" \
        "https://static2.fnnas.com/fnpack/fnpack-${FNPACK_VERSION}-${suffix}" || return 1
    chmod +x "$bin"
    echo "$bin"
}

FNPACK="$(ensure_fnpack)" || die "未找到 fnpack 且自动下载失败。请手动下载后放入 PATH：
  https://developer.fnnas.com/docs/cli/fnpack"

echo "==> 清理构建目录"
rm -rf "$BUILD_DIR"
rm -f "$PKG_DIR/${APP_NAME}.fpk"
mkdir -p "$STAGE/app"

echo "==> 复制包骨架"
cp -a "$PKG_DIR/manifest" "$PKG_DIR/ICON.PNG" "$PKG_DIR/ICON_256.PNG" "$STAGE/"
cp -a "$PKG_DIR/cmd" "$PKG_DIR/config" "$PKG_DIR/wizard" "$STAGE/"
cp -a "$PKG_DIR/app/ui" "$PKG_DIR/app/requirements.runtime.txt" "$STAGE/app/"
chmod +x "$STAGE/cmd/main" "$STAGE/cmd/install_init" "$STAGE/cmd/install_callback" \
    "$STAGE/cmd/uninstall_init" "$STAGE/cmd/uninstall_callback" \
    "$STAGE/cmd/upgrade_init" "$STAGE/cmd/upgrade_callback" \
    "$STAGE/cmd/config_init" "$STAGE/cmd/config_callback"

echo "==> 复制应用源码"
tar -C "$SRC_DIR" \
    --exclude='./.git' \
    --exclude='./fnos-app' \
    --exclude='./.uploads' \
    --exclude='./build' \
    --exclude='./data' \
    --exclude='./docs' \
    --exclude='./.venv' \
    --exclude='./.codegraph' \
    --exclude='./.reasonix' \
    --exclude='./.env' \
    --exclude='./Dockerfile' \
    --exclude='./Dockerfile国际源版' \
    --exclude='./.dockerignore' \
    --exclude='./docker-compose.yml' \
    --exclude='*.db' \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    -cf - . | tar -C "$STAGE/app" -xf -

echo "==> 打包（fnpack $(basename "$FNPACK")）"
SIGN_FLAG="--nosign"
if [ "${FN_SIGN:-0}" = "1" ]; then
    SIGN_FLAG=""
    echo "    使用已导入的开发者证书签名"
fi
( cd "$PKG_DIR" && "$FNPACK" build -d "$STAGE" $SIGN_FLAG )

[ -f "$PKG_DIR/${APP_NAME}.fpk" ] || die "fnpack 未生成 ${APP_NAME}.fpk"
mv -f "$PKG_DIR/${APP_NAME}.fpk" "$OUT_FPK"
rm -rf "$STAGE"

echo
echo "==> 完成: $OUT_FPK ($(du -h "$OUT_FPK" | awk '{print $1}'))"
case "$SIGN_FLAG" in
    --nosign) echo "    未签名包，仅用于本地手动安装，不能上架。" ;;
esac
echo "安装：飞牛应用中心 → 手动安装 → 选择上面的 .fpk"
