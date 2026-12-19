/**
 * Read-only runtime bridge launcher for the standalone coalition service.
 *
 * Resolution order for the Python interpreter:
 *   1. config.runtimePython        (CLI --runtime-python)
 *   2. EU4_PYTHON                  (environment)
 *   3. <repo>/runtime/python/python.exe     (bundled runtime, repo root)
 *   4. <service>/runtime/python/python.exe  (bundled runtime next to lib/)
 *   5. %DSH_HOME% (or ~/.dsh)/dsh-runtimes/dsh-primary-runtime/dependencies/python/python.exe
 *
 * The bridge only needs Python's standard library plus the bundled psutil
 * package in ./runtime/psutil; nothing here imports DeepSeek Harness code.
 */

import { execFile } from 'node:child_process'
import { access } from 'node:fs/promises'
import { constants as fsConstants } from 'node:fs'
import { homedir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)

export const RUNTIME_BRIDGE_SCRIPT = fileURLToPath(new URL('./runtime/bridge.py', import.meta.url))
/** eu4coalition/ (the service root). */
export const SERVICE_ROOT = fileURLToPath(new URL('..', import.meta.url))

async function readable(file) {
  try { await access(file, fsConstants.R_OK); return true } catch { return false }
}

/**
 * Ordered interpreter candidates.  Exported for tests and diagnostics; no
 * filesystem access happens here.
 */
export function runtimePythonCandidates(config = {}, env = process.env, home = homedir()) {
  const raw = [
    config.runtimePython,
    env.EU4_PYTHON,
    path.join(path.resolve(SERVICE_ROOT, '..'), 'runtime', 'python', 'python.exe'),
    path.join(SERVICE_ROOT, 'runtime', 'python', 'python.exe'),
    ...(env.DSH_HOME ? [path.join(env.DSH_HOME, 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'python.exe')] : []),
    path.join(home, '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'python.exe'),
  ].filter(Boolean)
  const seen = new Set()
  const candidates = []
  for (const candidate of raw) {
    const resolved = path.resolve(String(candidate))
    const key = process.platform === 'win32' ? resolved.toLowerCase() : resolved
    if (seen.has(key)) continue
    seen.add(key)
    candidates.push(resolved)
  }
  return candidates
}

export async function resolveRuntimePython(config = {}, env = process.env, home = homedir()) {
  for (const candidate of runtimePythonCandidates(config, env, home)) {
    if (await readable(candidate)) return candidate
  }
  throw new Error('runtime Python not found (set --runtime-python or EU4_PYTHON, or place runtime/python/python.exe)')
}

export async function captureRuntime({ config = {}, playerTag, actorTags = [], subjectPairs = [], playerMilTech = null } = {}) {
  const python = await resolveRuntimePython(config)
  const tags = [...new Set([playerTag, ...actorTags].filter(Boolean))].join(',')
  const args = [RUNTIME_BRIDGE_SCRIPT, '--player', playerTag || 'TUR', '--tags', tags]
  if (Number.isInteger(playerMilTech) && playerMilTech >= 0 && playerMilTech <= 32) {
    args.push('--miltech', String(playerMilTech))
  }
  const { stdout } = await execFileAsync(
    python,
    args,
    {
      encoding: 'utf8',
      timeout: 30000,
      maxBuffer: 16 * 1024 * 1024,
      windowsHide: true,
      env: {
        ...process.env,
        PYTHONUTF8: '1',
        PYTHONIOENCODING: 'utf-8',
        EU4_SUBJECT_PAIRS: JSON.stringify(subjectPairs),
      },
    },
  )
  const parsed = JSON.parse(stdout)
  if (!parsed || typeof parsed !== 'object') throw new Error('runtime bridge returned a non-object JSON value')
  return parsed
}
