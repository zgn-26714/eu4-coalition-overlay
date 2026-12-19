import { execFile } from 'node:child_process'
import { readdir, stat } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

import { analyzeDecodedSave } from './analyze.js'
import {
  loadChineseCountryNames,
  loadCountryNames,
  loadEnglishCountryNames,
  readEnabledMods,
} from './localisation.js'
import { discoverGameDirectories, discoverSaveFiles } from './path-discovery.js'

export {
  loadChineseCountryNames,
  loadCountryNames,
  loadEnglishCountryNames,
  readEnabledMods,
}

const execFileAsync = promisify(execFile)

export const RAKALY_PATH = fileURLToPath(new URL('../bin/rakaly.exe', import.meta.url))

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
 * Order: explicit config path -> EU4_SAVE -> newest .eu4 found automatically
 * in the user's real Documents save folder(s) and Steam Cloud mirrors.
 */
export async function resolveSavePath(config = {}) {
  const configured = config.savePath || process.env.EU4_SAVE
  const discoveryLog = config?.logging?.discovery ?? null
  if (configured) {
    const absolute = path.resolve(String(configured))
    const info = await stat(absolute)
    if (info.isDirectory()) {
      const newest = await newestSaveIn(absolute)
      if (newest) {
        discoveryLog?.info?.('saves.explicit', { path: newest, source: 'save-dir' })
        return newest
      }
      discoveryLog?.warn?.('saves.explicit_dir_empty', { directory: absolute })
      throw new Error(`存档目录中没有 .eu4 文件：${absolute}`)
    }
    discoveryLog?.info?.('saves.explicit', { path: absolute, source: 'save-file' })
    return absolute
  }
  const saves = await discoverSaveFiles({ userDir: config.userDir ?? null, logger: discoveryLog })
  if (saves.length > 0) return saves[0].path
  discoveryLog?.error?.('saves.resolve_failed', {
    reason: 'no .eu4 files found in automatic candidate directories',
    explicitUserDir: config.userDir ?? process.env.EU4_USER_DIR ?? null,
  })
  throw new Error('未找到存档：已自动搜索当前用户的 Documents 存档目录与 Steam 云存档目录')
}

export async function resolveGameDir(config = {}) {
  const explicit = config.gameDir || process.env.EU4_GAME_DIR
  const discoveryLog = config?.logging?.discovery ?? null
  if (explicit) {
    const candidate = path.resolve(String(explicit))
    try {
      if ((await stat(path.join(candidate, 'common', 'defines.lua'))).isFile()) {
        discoveryLog?.info?.('games.explicit', { path: candidate })
        return candidate
      }
      discoveryLog?.warn?.('games.explicit_invalid', { path: candidate, missing: 'common/defines.lua' })
    } catch (error) {
      // An invalid explicit override falls through to Steam auto-discovery.
      discoveryLog?.warn?.('games.explicit_invalid', { path: candidate, missing: 'common/defines.lua', error: error?.code || String(error) })
    }
  }
  const found = await discoverGameDirectories({ logger: discoveryLog })
  if (found[0]) {
    discoveryLog?.info?.('games.selected', { path: found[0], source: 'steam-auto-discovery' })
    return found[0]
  }
  discoveryLog?.warn?.('games.not_found', {
    explicit: explicit ? path.resolve(String(explicit)) : null,
    searched: 'Steam registry/conventional roots and libraryfolders.vdf',
  })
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
      const options = {}
      if (config?.userDir) options.userDir = config.userDir
      if (config?.logging?.discovery) options.logger = config.logging.discovery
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
          : {
              available: false,
              error: 'RUNTIME_UNAVAILABLE',
              ...(runtimeError ? { detail: runtimeError } : {}),
            }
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
