#!/usr/bin/env node
/**
 * eu4-coalition-service: standalone loopback HTTP API over the EU4 coalition
 * analysis engine in ./lib.  No DSH imports; runs with plain Node.  The old
 * DSH plugin has been uninstalled and removed.
 *
 *   node eu4coalition/service.mjs [--port 8768] [--save <file|dir>] ...
 *
 * Routes:
 *   GET /api/health
 *   GET /api/snapshot[?force=1]
 */

import http from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { readFile } from 'node:fs/promises'

import { MODEL_VERSION } from './lib/analyze.js'
import { CoalitionEngine, classifySaveError } from './lib/engine.js'
import { createServiceLoggers } from './lib/logger.js'
import { collectPathSummary } from './lib/path-discovery.js'
import { captureRuntime } from './lib/runtime-source.js'
import { isEu4Running } from './lib/game-process.js'

export const SERVICE_NAME = 'eu4-coalition-service'
export const SERVICE_VERSION = '1.0.0'
export const DEFAULT_PORT = 8768
export const DEFAULT_HOST = '127.0.0.1'
export const DEFAULT_RUNTIME_MS = 5000
export const DEFAULT_POLL_MS = 1000
export const DEFAULT_IDLE_EXIT_MS = 45000

export const USAGE = `eu4-coalition-service ${SERVICE_VERSION}

Usage: node eu4coalition/service.mjs [options]

  --port <n>               listen port on 127.0.0.1 (default 8768; env EU4_COALITION_PORT; 0 = ephemeral)
  --host 127.0.0.1         loopback host only (127.0.0.1 or localhost)
  --save <file-or-dir>     save file or directory (default: env EU4_SAVE, else newest .eu4 found in Documents / Steam Cloud)
  --game-dir <dir>         EU4 installation directory (also env EU4_GAME_DIR; default: auto-discover via Steam)
  --user-dir <dir>         EU4 user-data directory (also env EU4_USER_DIR; default: auto-discover Documents)
  --log-dir <dir>          local log folder (also env EU4_LOG_DIR; default: LOCALAPPDATA/EU4CoalitionOverlay/logs)
  --runtime-ms <ms>        runtime refresh interval (default 5000; 0 disables runtime entirely)
  --no-runtime             force save-only analysis (never start the runtime bridge)
  --runtime-python <path>  Python interpreter for the runtime bridge (also env EU4_PYTHON)
  --poll-ms <ms>           save stat polling interval (default 1000; 0 disables polling)
  --idle-exit-ms <ms>      exit after this long without HTTP requests (default 45000; 0 disables)
  --once                   decode once, print the snapshot JSON to stdout and exit (no server)
  --diagnose               print automatic path-discovery report JSON and exit (no service)
  --runtime-fixture <json> TEST ONLY: use this JSON as the captureRuntime result
  -h, --help               show this help

Routes (GET only):
  /api/health              { ok, service, version, pid }
  /api/snapshot            latest snapshot (waits for initial load if none yet)
  /api/snapshot?force=1    wait for one fresh decode + runtime capture, then return it
`

/** Parse CLI arguments.  Throws on unknown options, missing values or bad numbers. */
export function parseArgs(argv = []) {
  const out = {
    port: undefined,
    host: DEFAULT_HOST,
    save: undefined,
    gameDir: undefined,
    userDir: undefined,
    logDir: undefined,
    runtimeMs: DEFAULT_RUNTIME_MS,
    noRuntime: false,
    runtimePython: undefined,
    pollMs: DEFAULT_POLL_MS,
    idleExitMs: DEFAULT_IDLE_EXIT_MS,
    once: false,
    diagnose: false,
    runtimeFixture: undefined,
    help: false,
  }

  const intOption = (name, raw) => {
    if (typeof raw !== 'string' || !/^\d+$/.test(raw.trim())) throw new Error(`${name} expects a non-negative integer, got: ${raw}`)
    const n = Number(raw.trim())
    if (!Number.isSafeInteger(n)) throw new Error(`${name} is too large: ${raw}`)
    return n
  }

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]
    if (arg === '-h' || arg === '--help') { out.help = true; continue }
    if (arg === '--no-runtime') { out.noRuntime = true; continue }
    if (arg === '--once') { out.once = true; continue }
    if (arg === '--diagnose') { out.diagnose = true; continue }
    if (!arg.startsWith('--')) throw new Error(`unexpected argument: ${arg}`)
    let name = arg
    let value
    const eq = arg.indexOf('=')
    if (eq !== -1) {
      name = arg.slice(0, eq)
      value = arg.slice(eq + 1)
    } else {
      if (i + 1 >= argv.length) throw new Error(`missing value for ${name}`)
      value = argv[i + 1]
    }
    switch (name) {
      case '--port': out.port = intOption(name, value); break
      case '--host': out.host = value; break
      case '--save': out.save = value; break
      case '--game-dir': out.gameDir = value; break
      case '--user-dir': out.userDir = value; break
      case '--log-dir': out.logDir = value; break
      case '--runtime-ms': out.runtimeMs = intOption(name, value); break
      case '--runtime-python': out.runtimePython = value; break
      case '--poll-ms': out.pollMs = intOption(name, value); break
      case '--idle-exit-ms': out.idleExitMs = intOption(name, value); break
      case '--runtime-fixture': out.runtimeFixture = value; break
      default: throw new Error(`unknown option: ${name}`)
    }
    if (eq === -1) i += 1
  }

  if (out.port !== undefined && !(out.port >= 0 && out.port <= 65535)) throw new Error(`--port out of range: ${out.port}`)
  if (out.host !== '127.0.0.1' && out.host !== 'localhost') {
    throw new Error('only loopback listening is allowed: --host must be 127.0.0.1 (or localhost)')
  }
  // Bind localhost explicitly to IPv4 loopback so the UI always finds it at 127.0.0.1.
  out.host = DEFAULT_HOST
  return out
}

export function resolvePortOverride(env = process.env) {
  const raw = env.EU4_COALITION_PORT
  if (raw === undefined || raw === '') return undefined
  if (!/^\d+$/.test(String(raw).trim())) throw new Error(`EU4_COALITION_PORT expects an integer, got: ${raw}`)
  const port = Number(String(raw).trim())
  if (!(port >= 0 && port <= 65535)) throw new Error(`EU4_COALITION_PORT out of range: ${raw}`)
  return port
}

/** Build the engine used by both the server and --once. */
export function buildEngine(options = {}) {
  const config = {}
  if (options.save !== undefined) config.savePath = options.save
  if (options.gameDir !== undefined) config.gameDir = options.gameDir
  if (options.userDir !== undefined) config.userDir = options.userDir
  if (options.runtimePython !== undefined) config.runtimePython = options.runtimePython
  const loggers = options.loggers ?? null
  if (loggers) config.logging = loggers
  const runtimeFixture = options.runtimeFixture ?? null
  const noRuntime = options.noRuntime === true
  const runtimeMs = noRuntime ? 0 : (options.runtimeMs ?? DEFAULT_RUNTIME_MS)
  const runtimeOff = !(Number(runtimeMs) > 0)
  const getRuntime = runtimeOff || runtimeFixture !== null
    ? null
    : (input) => captureRuntime({ config, ...input })
  const log = options.log ?? (loggers ? (line) => loggers.service.info('engine', { message: line }) : (() => {}))
  const errorLog = options.errorLog ?? (loggers ? (line) => loggers.service.error('engine.error', { message: line }) : log)
  const runtimeLog = options.runtimeLog ?? (loggers ? (line) => loggers.runtime.info('runtime.state', { message: line }) : log)

  const engine = new CoalitionEngine({
    getConfig: () => config,
    getRuntime,
    runtimeFixture,
    runtimeMs,
    pollMs: options.pollMs ?? DEFAULT_POLL_MS,
    isGameRunning: options.isGameRunning ?? isEu4Running,
    decodeSave: options.decodeSave,
    resolveSavePath: options.resolveSavePath,
    resolveGameDir: options.resolveGameDir,
    loadCountryNames: options.loadCountryNames,
    log,
    errorLog,
    runtimeLog,
  })
  return { engine, config }
}

/** Load and sanity-check the hidden --runtime-fixture JSON file. */
export async function loadRuntimeFixture(file) {
  const text = await readFile(path.resolve(file), 'utf8')
  const parsed = JSON.parse(text.replace(/^\uFEFF/, ''))
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('--runtime-fixture must contain a JSON object shaped like captureRuntime output')
  }
  return parsed
}

function sendJson(res, status, payload, extraHeaders = {}) {
  if (res.writableEnded) return
  const body = JSON.stringify(payload)
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(body),
    'cache-control': 'no-store',
    ...extraHeaders,
  })
  res.end(body)
}

/**
 * Start the HTTP service.  Resolves once the server is listening; the first
 * save read is already running in the background.
 *
 * @returns {Promise<{server: import('node:http').Server, engine: CoalitionEngine,
 *   port: number, host: string, url: string, closed: Promise<{reason: string}>,
 *   close: (reason?: string) => Promise<void>}>}
 */
export async function startCoalitionService(options = {}) {
  const port = options.port ?? resolvePortOverride(process.env) ?? DEFAULT_PORT
  const host = options.host ?? DEFAULT_HOST
  if (host !== '127.0.0.1' && host !== 'localhost') throw new Error('only loopback listening is allowed (127.0.0.1)')
  const bindHost = DEFAULT_HOST
  const idleExitMs = options.idleExitMs ?? DEFAULT_IDLE_EXIT_MS
  const loggers = options.loggers ?? createServiceLoggers({
    dir: options.logDir ?? null,
    mirror: options.mirrorConsole ?? 'console',
  })
  const serviceLog = loggers.service
  const log = options.log ?? ((line) => serviceLog.info('engine', { message: line }))
  const errorLog = options.errorLog ?? ((line) => serviceLog.error('engine.error', { message: line }))
  serviceLog.info('service.starting', {
    pid: process.pid,
    port,
    host: bindHost,
    save: options.save ?? null,
    gameDir: options.gameDir ?? null,
    userDir: options.userDir ?? null,
    runtimeMs: options.noRuntime ? 0 : (options.runtimeMs ?? DEFAULT_RUNTIME_MS),
    pollMs: options.pollMs ?? DEFAULT_POLL_MS,
    idleExitMs,
    runtimeFixture: options.runtimeFixture ? true : false,
    logDir: loggers.dir,
  })

  const { engine } = buildEngine({ ...options, log, errorLog, loggers })
  try {
    await collectPathSummary({ logger: loggers.discovery, userDir: options.userDir ?? null })
  } catch (error) {
    loggers.discovery.error('discovery.report_failed', {
      message: error instanceof Error ? error.message : String(error),
    })
  }

  let lastActivity = Date.now()
  let inFlightHttp = 0
  let idleTimer = null
  let closing = null
  let resolveClosed
  const closed = new Promise((resolve) => { resolveClosed = resolve })

  const server = http.createServer((req, res) => {
    lastActivity = Date.now()
    inFlightHttp += 1
    res.on('close', () => {
      inFlightHttp -= 1
      lastActivity = Date.now()
    })
    handleRequest(req, res, engine, serviceLog)
      .catch((error) => {
        errorLog(`request failed: ${error instanceof Error ? error.stack ?? error.message : String(error)}`)
        if (!res.headersSent) sendJson(res, 500, { ok: false, error: 'INTERNAL_ERROR', modelVersion: MODEL_VERSION })
        else if (!res.writableEnded) res.end()
      })
  })

  async function close(reason = 'manual') {
    if (closing) return closing
    closing = (async () => {
      serviceLog.info('service.stopping', { reason })
      if (idleTimer) clearInterval(idleTimer)
      idleTimer = null
      engine.stop()
      await new Promise((resolve) => {
        let settled = false
        const finish = () => { if (!settled) { settled = true; resolve() } }
        try { server.close(finish) } catch { finish() }
        if (typeof server.closeAllConnections === 'function') server.closeAllConnections()
        const guard = setTimeout(finish, 2000)
        if (typeof guard.unref === 'function') guard.unref()
      })
      resolveClosed({ reason })
      serviceLog.info('service.closed', { reason })
      if (typeof options.onClose === 'function') {
        try { options.onClose(reason) } catch { /* ignore */ }
      }
    })()
    return closing
  }

  await new Promise((resolve, reject) => {
    const onError = (error) => { server.off('listening', onListening); reject(error) }
    const onListening = () => { server.off('error', onError); resolve() }
    server.once('error', onError)
    server.once('listening', onListening)
    try { server.listen(port, bindHost) } catch (error) { server.off('error', onError); server.off('listening', onListening); reject(error) }
  }).catch((error) => {
    engine.stop()
    serviceLog.error('service.listen_failed', {
      port,
      code: error?.code ?? null,
      message: error instanceof Error ? error.message : String(error),
    })
    throw error
  })

  const address = server.address()
  const actualPort = typeof address === 'object' && address ? address.port : port

  serviceLog.info('service.listening', {
    url: `http://${bindHost}:${actualPort}`,
    pid: process.pid,
    version: SERVICE_VERSION,
  })

  // First read starts immediately; the server is already listening.
  engine.start()

  if (idleExitMs > 0) {
    const tickMs = Math.max(25, Math.min(1000, Math.floor(idleExitMs / 4)))
    idleTimer = setInterval(() => {
      if (closing) return
      if (inFlightHttp > 0) return
      if (!engine.hasSnapshot()) return
      if (!engine.isIdle()) return
      if (Date.now() - lastActivity <= idleExitMs) return
      close('idle').catch(() => {})
    }, tickMs)
  }

  return {
    server,
    engine,
    port: actualPort,
    host: bindHost,
    url: `http://${bindHost}:${actualPort}`,
    closed,
    close,
    loggers,
  }
}

async function handleRequest(req, res, engine, serviceLog = null) {
  const method = req.method ?? 'GET'
  if (method !== 'GET') {
    sendJson(res, 405, { ok: false, error: 'METHOD_NOT_ALLOWED', modelVersion: MODEL_VERSION }, { Allow: 'GET' })
    return
  }
  let url
  try {
    url = new URL(req.url ?? '/', 'http://127.0.0.1')
  } catch {
    sendJson(res, 404, { ok: false, error: 'NOT_FOUND', modelVersion: MODEL_VERSION })
    return
  }
  if (url.pathname === '/api/health') {
    sendJson(res, 200, { ok: true, service: SERVICE_NAME, version: SERVICE_VERSION, pid: process.pid })
    return
  }
  if (url.pathname === '/api/snapshot') {
    const force = url.searchParams.get('force') === '1'
    try {
      const snapshot = await engine.getSnapshot(force)
      sendJson(res, 200, snapshot)
    } catch (error) {
      const code = classifySaveError(error)
      serviceLog?.error?.('snapshot.unavailable', {
        code,
        force,
        message: error instanceof Error ? error.message : String(error),
      })
      sendJson(res, 503, { ok: false, error: code, modelVersion: MODEL_VERSION })
    }
    return
  }
  sendJson(res, 404, { ok: false, error: 'NOT_FOUND', modelVersion: MODEL_VERSION })
}

/** --once: decode once, print the snapshot to stdout, exit. */
export async function runOnce(options = {}) {
  const loggers = options.loggers ?? createServiceLoggers({ dir: options.logDir ?? null, mirror: null })
  const serviceLog = loggers.service
  serviceLog.info('once.starting', {
    pid: process.pid,
    save: options.save ?? null,
    gameDir: options.gameDir ?? null,
    userDir: options.userDir ?? null,
    logDir: loggers.dir,
  })
  if (!options.resolveSavePath) {
    try {
      await collectPathSummary({ logger: loggers.discovery, userDir: options.userDir ?? null })
    } catch (error) {
      loggers.discovery.error('discovery.report_failed', {
        message: error instanceof Error ? error.message : String(error),
      })
    }
  }
  const { engine } = buildEngine({ ...options, loggers })
  engine.start()
  try {
    const snapshot = await engine.getSnapshot(false)
    serviceLog.info('once.complete', { date: snapshot.game?.date ?? null, player: snapshot.player?.tag ?? null })
    process.stdout.write(`${JSON.stringify(snapshot)}\n`)
    return snapshot
  } catch (error) {
    serviceLog.error('once.failed', { message: error instanceof Error ? error.message : String(error) })
    throw error
  } finally {
    engine.stop()
  }
}

async function main() {
  let args
  try {
    args = parseArgs(process.argv.slice(2))
  } catch (error) {
    console.error(`[eu4-coalition] ${error.message}`)
    console.error(USAGE)
    process.exit(2)
  }
  if (args.help) {
    console.log(USAGE)
    return
  }
  if (args.diagnose) {
    try {
      const report = await collectPathSummary({ userDir: args.userDir ?? null })
      process.stdout.write(`${JSON.stringify(report, null, 2)}\n`)
      process.exit(0)
    } catch (error) {
      console.error(`[eu4-coalition] diagnose failed: ${error instanceof Error ? error.message : String(error)}`)
      process.exit(1)
    }
  }
  const loggers = createServiceLoggers({ dir: args.logDir ?? null, mirror: null })
  const serviceLog = loggers.service
  const port = args.port ?? resolvePortOverride(process.env) ?? DEFAULT_PORT
  let runtimeFixture = null
  if (args.runtimeFixture !== undefined) {
    try {
      runtimeFixture = await loadRuntimeFixture(args.runtimeFixture)
    } catch (error) {
      serviceLog.error('service.fixture_load_failed', { path: args.runtimeFixture, message: error.message })
      console.error(`[eu4-coalition] cannot load --runtime-fixture: ${error.message}`)
      process.exit(2)
    }
  }

  if (args.once) {
    try {
      await runOnce({ ...args, port, runtimeFixture, loggers })
      process.exit(0)
    } catch (error) {
      serviceLog.error('service.once_failed', { message: error instanceof Error ? error.message : String(error) })
      console.error(`[eu4-coalition] ${error.message}`)
      process.exit(1)
    }
  }

  let service
  try {
    service = await startCoalitionService({ ...args, port, runtimeFixture, loggers })
  } catch (error) {
    const hint = error && error.code === 'EADDRINUSE' ? ` (port ${port} is already in use)` : ''
    serviceLog.error('service.start_failed', {
      message: error instanceof Error ? error.message : String(error),
      code: error?.code ?? null,
      hint,
    })
    console.error(`[eu4-coalition] failed to start: ${error.message}${hint}`)
    process.exit(1)
  }
  console.log(`[eu4-coalition] listening on ${service.url} (pid ${process.pid})`)
  if (runtimeFixture) console.log('[eu4-coalition] --runtime-fixture active: TEST/DEV ONLY, runtime bridge is not executed')

  const onSignal = () => {
    service.close('signal').then(() => process.exit(0)).catch(() => process.exit(0))
  }
  process.on('SIGINT', onSignal)
  process.on('SIGTERM', onSignal)
  process.on('SIGBREAK', onSignal)

  const { reason } = await service.closed
  if (reason === 'idle') {
    serviceLog.info('service.idle_exit', { reason })
    console.log('[eu4-coalition] idle timeout reached, exiting')
  }
  process.exit(0)
}

function isMainModule() {
  const entry = process.argv[1]
  if (!entry) return false
  const self = fileURLToPath(import.meta.url)
  const a = path.resolve(entry)
  const b = path.resolve(self)
  return process.platform === 'win32' ? a.toLowerCase() === b.toLowerCase() : a === b
}

if (isMainModule()) {
  main().catch((error) => {
    try {
      createServiceLoggers({ mirror: null }).service.error('service.fatal', {
        message: error instanceof Error ? error.message : String(error),
        stack: error instanceof Error ? error.stack ?? null : null,
      })
    } catch { /* logging must not mask the fatal error */ }
    console.error(`[eu4-coalition] fatal: ${error instanceof Error ? error.stack ?? error.message : String(error)}`)
    process.exit(1)
  })
}
