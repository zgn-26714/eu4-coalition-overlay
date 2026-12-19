/**
 * Dependency-free rotating logs for the standalone Node service.
 *
 * Logging is local and best-effort.  A missing/unwritable folder never throws
 * into the service or the runtime bridge.
 */

import {
  appendFileSync,
  existsSync,
  mkdirSync,
  renameSync,
  statSync,
  unlinkSync,
} from 'node:fs'
import os from 'node:os'
import path from 'node:path'

export const LOG_APP_DIR = 'EU4CoalitionOverlay'
export const LOG_SUBDIR = 'logs'
export const DEFAULT_MAX_BYTES = 2 * 1024 * 1024
export const DEFAULT_BACKUPS = 3
const FIELD_LIMIT = 8000

function envValue(env, name) {
  if (!env || typeof env !== 'object') return undefined
  const wanted = name.toLowerCase()
  for (const key of Object.keys(env)) {
    if (key.toLowerCase() === wanted) return env[key]
  }
  return undefined
}

export function defaultLogDir(env = process.env) {
  const local = envValue(env, 'LOCALAPPDATA')
  if (local) return path.join(local, LOG_APP_DIR, LOG_SUBDIR)
  return path.join(os.tmpdir(), LOG_APP_DIR, LOG_SUBDIR)
}

export function resolveLogDir(explicit = null, env = process.env) {
  if (explicit !== null && explicit !== undefined && String(explicit).trim()) {
    return path.resolve(String(explicit).trim())
  }
  const configured = envValue(env, 'EU4_LOG_DIR')
  if (configured && String(configured).trim()) return path.resolve(String(configured).trim())
  return path.resolve(defaultLogDir(env))
}

function cleanValue(value) {
  if (value === null || value === undefined) return ''
  let text
  if (typeof value === 'string') text = value
  else if (typeof value === 'object') {
    try { text = JSON.stringify(value) } catch { text = String(value) }
  } else text = String(value)
  text = text.replace(/\r/g, '\\r').replace(/\n/g, '\\n').replace(/\t/g, '\\t')
  if (text.length > FIELD_LIMIT) text = `${text.slice(0, FIELD_LIMIT)}…`
  return text
}

function fieldValue(value) {
  if (value && typeof value === 'object') {
    let text
    try { text = JSON.stringify(value) } catch { text = String(value) }
    text = text.replace(/\r/g, '\\r').replace(/\n/g, '\\n').replace(/\t/g, '\\t')
    if (text.length > FIELD_LIMIT) text = `${text.slice(0, FIELD_LIMIT)}…`
    return text
  }
  const text = cleanValue(value)
  if (!text || /[\s="]/.test(text)) return JSON.stringify(text)
  return text
}

export function formatLogLine(level, component, event, fields = {}, when = new Date()) {
  const parts = [when.toISOString(), `[${String(level).toUpperCase()}]`, `[${component}]`, String(event)]
  for (const [key, value] of Object.entries(fields ?? {})) {
    if (value === null || value === undefined) continue
    parts.push(`${key}=${fieldValue(value)}`)
  }
  return parts.join(' ')
}

function removeIfExists(file) {
  try { unlinkSync(file) } catch { /* already absent or not removable */ }
}

export function rotateLogFile(file, maxBytes = DEFAULT_MAX_BYTES, backups = DEFAULT_BACKUPS) {
  const target = String(file)
  if (backups <= 0) {
    removeIfExists(target)
    return
  }
  for (let index = backups; index > 1; index -= 1) {
    const source = `${target}.${index - 1}`
    if (existsSync(source)) {
      try { renameSync(source, `${target}.${index}`) } catch { /* best effort */ }
    }
  }
  if (existsSync(target)) {
    try { renameSync(target, `${target}.1`) } catch { /* best effort */ }
  }
}

export class RotatingLogger {
  constructor({
    dir,
    fileName = 'service.log',
    component = 'service',
    maxBytes = DEFAULT_MAX_BYTES,
    backups = DEFAULT_BACKUPS,
    mirror = null,
  }) {
    this.dir = path.resolve(String(dir))
    this.fileName = fileName
    this.file = path.join(this.dir, fileName)
    this.component = component
    this.maxBytes = Math.max(256, Number(maxBytes) || DEFAULT_MAX_BYTES)
    this.backups = Math.max(0, Number.isFinite(Number(backups)) ? Number(backups) : DEFAULT_BACKUPS)
    this.mirror = mirror
    this.lastError = null
    try { mkdirSync(this.dir, { recursive: true }) } catch (error) { this.lastError = error.message }
  }

  write(level, event, fields = {}) {
    const line = formatLogLine(level, this.component, event, fields)
    try {
      mkdirSync(this.dir, { recursive: true })
      const bytes = Buffer.byteLength(line, 'utf8') + 1
      if (existsSync(this.file)) {
        const size = statSync(this.file).size
        if (size > 0 && size + bytes > this.maxBytes) rotateLogFile(this.file, this.maxBytes, this.backups)
      }
      appendFileSync(this.file, `${line}\n`, 'utf8')
      this.lastError = null
    } catch (error) {
      this.lastError = error.message
    }
    if (this.mirror === 'console' || this.mirror === 'stdout') {
      if (level === 'ERROR' || level === 'WARNING' || level === 'WARN') console.error(line)
      else if (this.mirror === 'console') console.log(line)
    } else if (this.mirror === 'stderr') {
      console.error(line)
    }
    return line
  }

  debug(event, fields = {}) { return this.write('DEBUG', event, fields) }
  info(event, fields = {}) { return this.write('INFO', event, fields) }
  warn(event, fields = {}) { return this.write('WARNING', event, fields) }
  error(event, fields = {}) { return this.write('ERROR', event, fields) }
}

export function createServiceLoggers({ dir = null, mirror = 'console', env = process.env } = {}) {
  const logDir = resolveLogDir(dir, env)
  const make = (fileName, component, mirrorMode) => new RotatingLogger({
    dir: logDir,
    fileName,
    component,
    mirror: mirrorMode,
  })
  return {
    dir: logDir,
    service: make('service.log', 'service', mirror),
    discovery: make('discovery.log', 'discovery', null),
    runtime: make('runtime.log', 'runtime', mirror),
  }
}
