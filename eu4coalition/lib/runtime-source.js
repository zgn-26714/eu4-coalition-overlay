/**
 * Read-only runtime bridge launcher for the standalone coalition service.
 *
 * Resolution order for the Python interpreter:
 *   1. config.runtimePython        (CLI --runtime-python)
 *   2. EU4_PYTHON                  (environment)
 *   3. <repo>/runtime/python/python.exe     (bundled runtime, repo root)
 *   4. <service>/runtime/python/python.exe  (bundled runtime next to lib/)
 *   5. python.exe / python3.exe discovered in the current PATH
 *
 * The bridge only needs Python's standard library plus the bundled psutil
 * package in ./runtime/psutil; nothing here imports DeepSeek Harness code.
 */

import { execFile } from 'node:child_process'
import { access } from 'node:fs/promises'
import { constants as fsConstants } from 'node:fs'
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

function envValue(env, name) {
  if (!env || typeof env !== 'object') return undefined
  const wanted = name.toLowerCase()
  for (const key of Object.keys(env)) {
    if (key.toLowerCase() === wanted) return env[key]
  }
  return undefined
}

function pythonCandidatesFromPath(env, platform) {
  const rawPath = String(envValue(env, 'PATH') ?? '')
  if (!rawPath) return []
  const executableNames = platform === 'win32' ? ['python.exe', 'python3.exe'] : ['python3', 'python']
  const delimiter = platform === 'win32' ? ';' : ':'
  const out = []
  for (const rawDir of rawPath.split(delimiter)) {
    const dir = rawDir.trim().replace(/^"(.*)"$/, '$1')
    if (!dir) continue
    for (const name of executableNames) out.push(path.resolve(dir, name))
  }
  return out
}

/**
 * Ordered interpreter candidates.  Exported for tests and diagnostics; no
 * filesystem access happens here.
 */
export function runtimePythonCandidates(config = {}, env = process.env, platform = process.platform) {
  const raw = [
    config.runtimePython,
    env.EU4_PYTHON,
    path.join(path.resolve(SERVICE_ROOT, '..'), 'runtime', 'python', 'python.exe'),
    path.join(SERVICE_ROOT, 'runtime', 'python', 'python.exe'),
    ...pythonCandidatesFromPath(env, platform),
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

export async function resolveRuntimePython(config = {}, env = process.env) {
  for (const candidate of runtimePythonCandidates(config, env)) {
    if (await readable(candidate)) return candidate
  }
  throw new Error('runtime Python not found (set --runtime-python or EU4_PYTHON, place runtime/python/python.exe, or install Python on PATH)')
}

export async function captureRuntime({ config = {}, playerTag, actorTags = [], subjectPairs = [], playerMilTech = null } = {}) {
  const python = await resolveRuntimePython(config)
  const tags = [...new Set([playerTag, ...actorTags].filter(Boolean))].join(',')
  const args = [RUNTIME_BRIDGE_SCRIPT, '--player', playerTag || 'TUR', '--tags', tags]
  if (Number.isInteger(playerMilTech) && playerMilTech >= 0 && playerMilTech <= 32) {
    args.push('--miltech', String(playerMilTech))
  }
  let stdout
  try {
    ;({ stdout } = await execFileAsync(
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
    ))
  } catch (error) {
    const stderr = String(error?.stderr ?? '').trim()
    const code = error?.code ?? 'UNKNOWN'
    const signal = error?.signal ? ` signal=${error.signal}` : ''
    const reason = error?.killed ? 'timeout/killed' : (stderr || error?.message || String(error))
    throw new Error(`runtime bridge failed: python=${python} code=${code}${signal}: ${reason}`)
  }
  const parsed = JSON.parse(stdout)
  if (!parsed || typeof parsed !== 'object') throw new Error('runtime bridge returned a non-object JSON value')
  return parsed
}
