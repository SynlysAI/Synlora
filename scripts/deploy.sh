#!/usr/bin/env bash
# Synlora 日常更新入口。
#
# 环境必须显式给出，不设默认值，避免把生产 Compose 的更新打到测试环境或反过来：
#   ./scripts/deploy.sh test            # 测试环境：git pull，后端靠 bind mount 热重载
#   ./scripts/deploy.sh prod            # 生产环境：git pull，重建镜像并重启 web
#   ./scripts/deploy.sh test --web      # 只更新前端
#   ./scripts/deploy.sh prod --backend  # 只更新后端（含迁移器）
#   ./scripts/deploy.sh prod --skip-pull  # 部署当前检出，不拉远端
#
# 本脚本只覆盖不改 schema 的日常更新。检出的代码要求的 schema 版本与数据库不一致时
# 直接拒绝，schema 变更走 docs/advanced/deployment.md 的停机迁移流程。
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

usage() {
  cat <<'EOF'
用法: ./scripts/deploy.sh <test|prod> [选项]

环境（必填，无默认值）:
  test    开发 Compose（docker-compose.yml + .env），后端源码挂载、热重载
  prod    生产 Compose（docker-compose.prod.yml + .env.prod），代码打包在镜像里

选项:
  --web        只更新前端
  --backend    只更新后端（迁移器、api、worker、sandbox-provisioner）
  --skip-pull  部署当前检出的代码，不执行 git pull
  -h, --help   显示本说明

不带 --web / --backend 时同时更新前端和后端。
schema 版本不一致时脚本拒绝执行，不在这里做停机迁移。
EOF
}

log() {
  printf '==> %s\n' "$*"
}

die() {
  printf '错误: %s\n' "$*" >&2
  exit 1
}

# 从 env 文件读取一个值；文件不存在或没有该键时返回空。
env_value() {
  local file="$1" name="$2" line
  [ -f "$file" ] || return 0
  line="$(grep -E "^${name}=" "$file" | tail -n 1 || true)"
  printf '%s' "${line#"${name}="}"
}

# 从源码读取 schema 版本常量，避免把版本号再抄一份进脚本。
schema_constant() {
  local name="$1" value
  value="$(sed -n "s/^${name} = \\([0-9][0-9]*\\)\$/\\1/p" \
    backend/package/yuxi/storage/postgres/manager.py)"
  [ -n "$value" ] || die "无法从 manager.py 读取 ${name}"
  printf '%s' "$value"
}

environment=""
update_web=0
update_backend=0
skip_pull=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    test | prod)
      [ -z "$environment" ] || die "环境参数重复: $1"
      environment="$1"
      ;;
    --web)
      update_web=1
      ;;
    --backend)
      update_backend=1
      ;;
    --skip-pull)
      skip_pull=1
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      usage >&2
      die "无法识别的参数: $1"
      ;;
  esac
  shift
done

if [ -z "$environment" ]; then
  usage >&2
  die "必须显式指定环境: test 或 prod"
fi

# 两个开关都不给 = 前后端都更新。
if [ "$update_web" -eq 0 ] && [ "$update_backend" -eq 0 ]; then
  update_web=1
  update_backend=1
fi

if [ "$environment" = "test" ]; then
  compose_file="docker-compose.yml"
  env_file=".env"
  default_web_port="5173"
else
  compose_file="docker-compose.prod.yml"
  env_file=".env.prod"
  default_web_port="80"
fi

[ -f "$env_file" ] || die "缺少 ${env_file}，测试环境运行 bash scripts/init.sh，生产环境见 docs/advanced/deployment.md"

compose=(docker compose --env-file "$env_file" -f "$compose_file")
# 容器注入与 Compose 插值必须读同一份配置，见部署文档「环境隔离」。
export YUXI_ENV_FILE="$env_file"

if [ "$skip_pull" -eq 0 ]; then
  log "拉取代码 (git pull --ff-only)"
  git pull --ff-only
else
  log "跳过 git pull，部署当前检出 $(git rev-parse --short HEAD)"
fi

# 数据库里的 schema 版本。库还没有版本表（全新部署）时返回空，交给 up 里的迁移器初始化。
db_schema_version() {
  local domain="$1"
  "${compose[@]}" exec -T postgres \
    psql -v ON_ERROR_STOP=1 -tA -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-yuxi}" \
    -c "SELECT version FROM yuxi_schema_migrations WHERE domain = '${domain}'" 2>/dev/null \
    | tr -d '[:space:]' || true
}

# 日常更新不负责 schema 变更：版本不一致就停，避免在旧进程上热重载新代码或跳过停机窗口。
guard_schema() {
  log "核对 schema 版本"
  local required_business required_knowledge db_business db_knowledge
  required_business="$(schema_constant BUSINESS_SCHEMA_VERSION)"
  required_knowledge="$(schema_constant KNOWLEDGE_SCHEMA_VERSION)"
  db_business="$(db_schema_version business)"
  db_knowledge="$(db_schema_version knowledge)"

  if [ -z "$db_business" ] && [ -z "$db_knowledge" ]; then
    log "数据库还没有 schema 版本记录，视为首次部署，由 storage-migrator 初始化"
    return 0
  fi

  local mismatch=""
  if [ "$db_business" != "$required_business" ]; then
    mismatch="business=${db_business:-缺失}(代码要求 ${required_business})"
  fi
  if [ "$db_knowledge" != "$required_knowledge" ]; then
    mismatch="${mismatch:+${mismatch}, }knowledge=${db_knowledge:-缺失}(代码要求 ${required_knowledge})"
  fi
  if [ -n "$mismatch" ]; then
    die "schema 版本不一致: ${mismatch}。日常更新不处理 schema 变更，请按 docs/advanced/deployment.md「包含 schema 变更的更新」停机迁移后再运行本脚本"
  fi
  log "schema 一致: business=${db_business}, knowledge=${db_knowledge}"
}

deploy_test_backend() {
  # api 用 uvicorn --reload、worker 用 watchfiles，源码挂载后拉取即生效，不重建镜像。
  # up 只在 Compose 配置变化时重建容器；Python 依赖或 Dockerfile 改动不会在这里构建。
  log "测试环境更新后端（源码挂载，热重载生效）"
  "${compose[@]}" up -d api worker sandbox-provisioner
}

deploy_test_web() {
  log "测试环境更新 web（源码挂载，即时生效）"
  "${compose[@]}" up -d web
  # public profile 未启用时 web-prod 不存在，只更新正在运行的那个。
  if "${compose[@]}" --profile public ps --services --status running | grep -qx web-prod; then
    log "web-prod 正在运行，重建生产构建静态站点"
    "${compose[@]}" --profile public up -d --build web-prod
  fi
}

deploy_prod_backend() {
  # api 镜像同时供 api、worker、storage-migrator 使用，只构建一次。
  log "生产环境构建 api 与 sandbox-provisioner 镜像"
  "${compose[@]}" build api sandbox-provisioner
  # up 会先跑 storage-migrator，退出码 0 后才重建 api 与 worker；迁移失败时 up 中止。
  log "生产环境启动迁移器并更新 api、worker、sandbox-provisioner"
  "${compose[@]}" up -d api worker sandbox-provisioner
}

deploy_prod_web() {
  log "生产环境构建并更新 web"
  "${compose[@]}" build web
  "${compose[@]}" up -d web
}

restart_prod_web_proxy() {
  # web 的 nginx 只在启动时解析一次 api 地址；api 容器重建后不重启 web，/api 全部 502。
  log "重启 web，刷新 nginx 对 api 的解析"
  "${compose[@]}" restart web
}

check_ready() {
  local web_port ready_url
  web_port="$(env_value "$env_file" YUXI_WEB_PORT)"
  web_port="${web_port:-$default_web_port}"
  # 生产 web 反代 /api；测试环境 web 不反代，直接打 api 发布端口。
  if [ "$environment" = "prod" ]; then
    ready_url="http://127.0.0.1:${web_port}/api/system/ready"
  else
    local api_port
    api_port="$(env_value "$env_file" YUXI_API_PORT)"
    ready_url="http://127.0.0.1:${api_port:-5050}/api/system/ready"
  fi

  log "等待就绪: ${ready_url}"
  local attempt
  for attempt in $(seq 1 36); do
    if curl --fail --silent --show-error --max-time 10 "$ready_url" >/dev/null; then
      log "就绪检查通过"
      return 0
    fi
    sleep 5
  done
  die "就绪检查超时（3 分钟）。查看日志: ${compose[*]} logs --tail=200 api worker"
}

guard_schema

if [ "$environment" = "test" ]; then
  [ "$update_backend" -eq 1 ] && deploy_test_backend
  [ "$update_web" -eq 1 ] && deploy_test_web
else
  [ "$update_web" -eq 1 ] && deploy_prod_web
  [ "$update_backend" -eq 1 ] && deploy_prod_backend
  # 后端重建过 api，或只更新了 web 自己，都要让 nginx 重新解析上游。
  [ "$update_backend" -eq 1 ] || [ "$update_web" -eq 1 ] && restart_prod_web_proxy
fi

check_ready

log "部署完成: ${environment} ($(git rev-parse --short HEAD))"
printf '容器状态:\n'
"${compose[@]}" ps api worker web sandbox-provisioner
