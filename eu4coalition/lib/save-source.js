import { execFile } from 'node:child_process'
import { access, readdir, stat } from 'node:fs/promises'
import { constants as fsConstants } from 'node:fs'
import { homedir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

import { analyzeDecodedSave } from './analyze.js'
import {
  defaultUserDirectory,
  loadChineseCountryNames,
  loadCountryNames,
  loadEnglishCountryNames,
  readEnabledMods,
} from './localisation.js'

export {
  defaultUserDirectory,
  loadChineseCountryNames,
  loadCountryNames,
  loadEnglishCountryNames,
  readEnabledMods,
}

const execFileAsync = promisify(execFile)

export const RAKALY_PATH = fileURLToPath(new URL('../bin/rakaly.exe', import.meta.url))
export const DEFAULT_SAVE_NAME = 'mohan_mode.eu4'
export const DEFAULT_GAME_DIRS = [
  'D:\\program\\steamapps\\common\\Europa Universalis IV',
  'C:\\Program Files (x86)\\Steam\\steamapps\\common\\Europa Universalis IV',
  'C:\\Program Files\\Steam\\steamapps\\common\\Europa Universalis IV',
]

async function exists(filePath) {
  try {
    await access(filePath, fsConstants.F_OK)
    return true
  } catch {
    return false
  }
}

export function defaultSaveDirectory() {
  return path.join(homedir(), 'Documents', 'Paradox Interactive', 'Europa Universalis IV', 'save games')
}

async function newestSaveIn(directory) {
  let entries
  try {
    entries = await readdir(directory, { withFileTypes: true })
  } catch {
    return null
  }
  const saves = []
  for (const entry of entries) {
    if (!entry.isFile() || !/\.eu4$/i.test(entry.name)) continue
    // A game write in progress uses temporary suffixes such as .tmp.
    if (/\.tmp$/i.test(entry.name)) continue
    try {
      const info = await stat(path.join(directory, entry.name))
      saves.push({ path: path.join(directory, entry.name), mtimeMs: info.mtimeMs })
    } catch {
      // The save may have disappeared while enumerating.
    }
  }
  saves.sort((a, b) => b.mtimeMs - a.mtimeMs)
  return saves[0]?.path ?? null
}

/**
 * Resolve the EU4 save without writing to the game directory.
 * Order: explicit config path -> EU4_SAVE -> known current save -> newest .eu4.
 */
export async function resolveSavePath(config = {}) {
  const configured = config.savePath || process.env.EU4_SAVE
  if (configured) {
    const absolute = path.resolve(String(configured))
    const info = await stat(absolute)
    if (info.isDirectory()) {
      const newest = await newestSaveIn(absolute)
      if (newest) return newest
      throw new Error(`存档目录中没有 .eu4 文件：${absolute}`)
    }
    return absolute
  }
  const saveDirectory = defaultSaveDirectory()
  const preferred = path.join(saveDirectory, DEFAULT_SAVE_NAME)
  if (await exists(preferred)) return preferred
  const newest = await newestSaveIn(saveDirectory)
  if (newest) return newest
  throw new Error(`未找到存档：${saveDirectory}`)
}

export async function resolveGameDir(config = {}) {
  const candidates = [
    config.gameDir || process.env.EU4_GAME_DIR,
    ...DEFAULT_GAME_DIRS,
  ].filter(Boolean)
  for (const candidate of candidates) {
    if (await exists(path.join(candidate, 'common', 'defines.lua'))) return candidate
  }
  return null
}

// Country names are display-only sugar.  `loadCountryNames` (re-exported from
// ./localisation.js) defaults to the enabled Chinese localisation mod and
// falls back to the base game's English names when that mod is absent.  A
// missing localisation entry ultimately falls back to the three-letter tag in
// analyze.js / engine.js.  All reads are read-only.

export async function decodeSave(savePath) {
  const { stdout } = await execFileAsync(
    RAKALY_PATH,
    ['json', savePath, '--duplicate-keys', 'group'],
    {
      encoding: 'utf8',
      maxBuffer: 512 * 1024 * 1024,
      windowsHide: true,
      timeout: 45000,
    },
  )
  return JSON.parse(stdout)
}

/**
 * Decode on demand, reuse a parsed snapshot while mtime + size are unchanged,
 * and keep the most recent good snapshot if the game is midway through a write.
 */
export class CoalitionSaveService {
  constructor(options = {}) {
    this.getConfig = options.getConfig ?? (() => ({}))
    this.getRuntime = options.getRuntime ?? null
    this.cache = null
    this.lastGood = null
    this.inflight = null
    this.namesCache = new Map()
  }

  invalidate() {
    this.cache = null
  }

  async namesFor(gameDir, config = {}) {
    const key = `${gameDir ?? ''}\u0000${config?.userDir ?? process.env.EU4_USER_DIR ?? ''}`
    if (!this.namesCache.has(key)) {
      const options = config?.userDir ? { userDir: config.userDir } : {}
      this.namesCache.set(key, loadCountryNames(gameDir, options))
    }
    return this.namesCache.get(key)
  }

  async getSnapshot(force = false) {
    if (!force && this.inflight) return this.inflight
    // A manual refresh must not silently attach to an older non-forced read.
    // Wait for that read to settle, then start a fresh decode.
    if (force && this.inflight) {
      try {
        await this.inflight
      } catch {
        // The caller still receives the fresh attempt below (or its error).
      }
      if (this.inflight) return this.inflight
    }
    this.inflight = this.#getSnapshot(force).finally(() => {
      this.inflight = null
    })
    return this.inflight
  }

  async #getSnapshot(force) {
    const started = Date.now()
    try {
      const config = this.getConfig() ?? {}
      const savePath = await resolveSavePath(config)
      const before = await stat(savePath)
      if (!force && this.cache
        && this.cache.savePath === savePath
        && this.cache.mtimeMs === before.mtimeMs
        && this.cache.size === before.size) {
        return this.cache.snapshot
      }

      const gameDir = await resolveGameDir(config)
      const [decoded, names] = await Promise.all([
        decodeSave(savePath),
        this.namesFor(gameDir, config),
      ])
      const after = await stat(savePath)
      if (after.mtimeMs !== before.mtimeMs || after.size !== before.size) {
        throw new Error('存档正在写入，请稍后重试')
      }
      let runtime
      let runtimeError = null
      if (this.getRuntime) {
        const actorTags = Object.entries(decoded.countries)
          .filter(([tag, country]) => tag !== decoded.player && country?.preferred_coalition_target === decoded.player)
          .map(([tag]) => tag)
        const subjectPairs = []
        for (const owner of [decoded.player, ...actorTags]) {
          const raw = decoded.countries?.[owner]?.subjects
          const list = Array.isArray(raw) ? raw : (raw ? [raw] : [])
          for (const item of list) {
            const subject = typeof item === 'string' ? item : (item?.country ?? item?.tag ?? null)
            if (typeof subject === 'string' && /^[A-Z0-9]{3}$/.test(subject)) subjectPairs.push([owner, subject])
          }
        }
        const parsedMilTech = Number(decoded.countries?.[decoded.player]?.technology?.mil_tech)
        const playerMilTech = Number.isInteger(parsedMilTech) ? parsedMilTech : null
        try {
          runtime = await this.getRuntime({ decoded, playerTag: decoded.player, actorTags, subjectPairs, playerMilTech })
        } catch (error) {
          runtimeError = error instanceof Error ? error.message : String(error)
        }
      }
      const snapshot = analyzeDecodedSave(decoded, {
        names,
        ...(runtime ? { runtime } : {}),
      })
      if (this.getRuntime) {
        snapshot.runtime = runtime?.available
          ? {
              available: true,
              capturedAt: runtime.capturedAt,
              pid: runtime.pid,
              warnings: runtime.warnings ?? [],
            }
          : { available: false, error: runtimeError ? 'RUNTIME_UNAVAILABLE' : 'RUNTIME_UNAVAILABLE' }
      }
      snapshot.source = {
        saveFile: path.basename(savePath),
        savePath,
        saveMtimeMs: after.mtimeMs,
        saveSize: after.size,
        refreshedAt: new Date().toISOString(),
        decodeMs: Date.now() - started,
        stale: false,
      }
      this.cache = { savePath, mtimeMs: after.mtimeMs, size: after.size, snapshot }
      this.lastGood = snapshot
      return snapshot
    } catch (error) {
      if (this.lastGood) {
        return {
          ...this.lastGood,
          source: {
            ...this.lastGood.source,
            stale: true,
            refreshError: error instanceof Error ? error.message : String(error),
          },
        }
      }
      throw error
    }
  }
}
