/**
 * wsmotion DSH 接入层：把 MotionForge 的 stdio MCP 服务器注册到 DSH。
 *
 * 本文件不包含任何绝对路径。仓库根目录与 Python 解释器都在运行时推导：
 *
 *   1. config.root（用户在 cordis.patch.yml 里显式指定时）
 *   2. 环境变量 WSMOTION_ROOT
 *   3. 本包所在目录，以及它的各级父目录中第一个含
 *      motionforge/studio/mcp_server.py 的目录
 *
 * 找不到时只记录一条可执行的诊断并跳过注册，不抛出异常——
 * 让 DSH 照常启动，只是不出现这六个工具。
 */

import { existsSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/** 仓库根的判定标记：MCP 服务器入口。 */
const ROOT_MARKER = join('motionforge', 'studio', 'mcp_server.py')

/** 从本包目录向上搜索的最大层数。 */
const MAX_PARENT_DEPTH = 4

export const name = 'wsmotion-mcp'

/** mcpManager 是 DSH 的全局 MCP 服务器管理器（Settings 与插件共用同一张表）。 */
export const inject = ['mcpManager']

/**
 * 判断一个目录是否是 Ws-Motion 仓库根。
 * @param {string} dir 待检查的绝对目录
 */
function isRepoRoot(dir) {
  try {
    return existsSync(join(dir, ROOT_MARKER))
  } catch {
    return false
  }
}

/**
 * 定位仓库根目录。返回 undefined 表示找不到。
 * 优先级：环境变量 WSMOTION_ROOT → 本包目录及其父目录。
 */
function locateRoot() {
  const fromEnv = process.env.WSMOTION_ROOT
  if (fromEnv) {
    const candidate = resolve(fromEnv)
    if (isRepoRoot(candidate)) return candidate
  }

  // 本包默认以 link 方式安装在 <repo>/dsh，因此父目录通常就是仓库根。
  let dir = dirname(fileURLToPath(import.meta.url))
  for (let depth = 0; depth <= MAX_PARENT_DEPTH; depth += 1) {
    if (isRepoRoot(dir)) return dir
    const parent = dirname(dir)
    if (parent === dir) break
    dir = parent
  }

  return undefined
}

/**
 * 选择仓库虚拟环境里的解释器；虚拟环境缺失时回退到 PATH 上的 python。
 * @param {string} root 仓库根
 */
function resolvePython(root) {
  const candidates =
    process.platform === 'win32'
      ? [join(root, '.venv', 'Scripts', 'python.exe')]
      : [join(root, '.venv', 'bin', 'python')]

  for (const candidate of candidates) {
    if (existsSync(candidate)) return { command: candidate, fromVenv: true }
  }

  return { command: process.platform === 'win32' ? 'python' : 'python3', fromVenv: false }
}

/**
 * @param {import('@deepseek-ai/cordis').Context} ctx
 */
export function apply(ctx) {
  const root = locateRoot()
  if (!root) {
    ctx.logger.error(
      'wsmotion: 找不到 Ws-Motion 仓库根目录，wsmotion MCP 工具未注册。'
        + ' 请设置环境变量 WSMOTION_ROOT 指向仓库根目录后重启 DSH。',
    )
    return
  }

  const python = resolvePython(root)
  if (!python.fromVenv) {
    ctx.logger.warn(
      `wsmotion: ${root} 下没有 .venv，回退到 PATH 上的 "${python.command}"。`
        + ' 若 MotionForge 依赖未装在该解释器上，工具调用会失败。',
    )
  }

  ctx.mcpManager.register('wsmotion', {
    transport: 'stdio',
    command: python.command,
    args: ['-m', 'motionforge.studio.mcp_server'],
    cwd: root,
    env: {
      PYTHONPATH: root,
      PYTHONIOENCODING: 'utf-8',
    },
    // 首次握手要导入 skia / fastapi，冷启动约 1–3 秒。
    startupTimeoutMs: 30000,
    // 拼图与渲染是同步阻塞调用，单次可能跑十几秒。
    toolCallTimeoutMs: 120000,
  })

  ctx.logger.info(`wsmotion: 已注册 MCP 服务器（root=${root}）`)
}
