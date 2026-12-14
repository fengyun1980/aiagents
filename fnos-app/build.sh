#!/bin/bash
# 构建飞牛 fnOS 原生应用安装包
# 用法: ./build.sh
set -euo pipefail

PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
SRC_DIR="$(cd "$PKG_DIR/.." && pwd)"

read_manifest() {
    grep -E "^${1}=" "$PKG_DIR/manifest" | head -n 1 | cut -d= -f2- | tr -d '[:space:]'
}

APP_NAME="$(read_manifest appname)"
VERSION="$(read_manifest version)"
BUILD_DIR="$PKG_DIR/build"
STAGE="$BUILD_DIR/pkg"
OUT_FPK="$BUILD_DIR/${APP_NAME}-${VERSION}.fpk"

echo "==> 清理构建目录"
rm -rf "$BUILD_DIR"
mkdir -p "$STAGE/app" "$BUILD_DIR"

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

echo "==> 统计包内容"
STAGE_SIZE=$(du -sh "$STAGE" | awk '{print $1}')
echo "    暂存目录: $STAGE ($STAGE_SIZE)"

echo "==> 打包"
if command -v fnpack >/dev/null 2>&1; then
    ( cd "$STAGE" && fnpack pack )
    PRODUCED=$(find "$STAGE" "$PKG_DIR" -maxdepth 2 -name "*.fpk" -newer "$PKG_DIR/manifest" 2>/dev/null | head -n 1)
    if [ -n "$PRODUCED" ]; then
        mv "$PRODUCED" "$OUT_FPK"
    fi
else
    echo "    未检测到 fnpack，使用 tar.gz 兜底打包（仅便于传输与检查，正式安装请用 fnpack）"
    tar -czf "$OUT_FPK" -C "$STAGE" .
fi

if [ -f "$OUT_FPK" ]; then
    echo "==> 完成: $OUT_FPK ($(du -h "$OUT_FPK" | awk '{print $1}'))"
else
    echo "==> 打包失败：未生成 $OUT_FPK" >&2
    exit 1
fi

echo
echo "安装：飞牛应用中心 → 手动安装 → 选择上面的 .fpk 文件"
echo "fnpack 下载：https://developer.fnnas.com/docs/cli/fnpack"
