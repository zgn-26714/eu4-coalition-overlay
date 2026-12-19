/**
 * Automatic discovery of the user's EU4 directories, Steam libraries and saves.
 *
 * Nothing here assumes a particular drive letter, Windows user name, Steam
 * library, save name or DSH installation.  Explicit paths remain supported by
 * the callers; this module only answers "where would the current machine put
 * it by default?" and is safe to call again when a save has not appeared yet.
 *
 * Windows metadata is read through the built-in PowerShell once and cached.
 * Registry / Known Folder failures are non-fatal: callers fall back to
 * environment-derived conventional directories.
 */

import { execFile } from 'node:child_process'
import { readFile, readdir, stat } from 'node:fs/promises'
import { homedir } from 'node:os'
import path from 'node:path'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)

export const EU4_APP_ID = '236850'
export const EU4_INSTALL_DIR_NAME = 'Europa Universalis IV'
export const EU4_USER_DIR_NAMES = Object.freeze(['Europa Universalis IV', 'Europa Universalis 4'])
export const PARADOX_INTERACTIVE = 'Paradox Interactive'
export const SAVE_GAMES_DIR_NAME = 'save games'

const PROBE_SCRIPT = [
  "$ErrorActionPreference = 'SilentlyContinue'",
  "$ProgressPreference = 'SilentlyContinue'",
  "$documents = [Environment]::GetFolderPath('MyDocuments')",
  '$steam = New-Object System.Collections.Generic.List[string]',
  '$keys = @(',
  "  @{ Path = 'HKCU:\\Software\\Valve\\Steam'; Name = 'SteamPath' },",
  "  @{ Path = 'HKCU:\\Software\\Valve\\Steam'; Name = 'InstallPath' },",
  "  @{ Path = 'HKLM:\\SOFTWARE\\WOW6432Node\\Valve\\Steam'; Name = 'InstallPath' },",
  "  @{ Path = 'HKLM:\\SOFTWARE\\WOW6432Node\\Valve\\Steam'; Name = 'SteamPath' },",
  "  @{ Path = 'HKLM:\\SOFTWARE\\Valve\\Steam'; Name = 'InstallPath' },",
  "  @{ Path = 'HKLM:\\SOFTWARE\\Valve\\Steam'; Name = 'SteamPath' }",
  ')',
  'foreach ($k in $keys) {',
  '  $item = Get-ItemProperty -LiteralPath $k.Path -ErrorAction SilentlyContinue',
  '  if ($null -eq $item) { continue }',
  '  $prop = $item.PSObject.Properties[$k.Name]',
  '  if ($null -ne $prop -and $prop.Value) { [void]$steam.Add([string]$prop.Value) }',
  '}',
  "$obj = [pscustomobject]@{ documents = [string]$documents; steam = @($steam.ToArray()) }",
  '[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)',
  '$obj | ConvertTo-Json -Compress',
].join('\n')

const probeCache = new Map()
const saveLogState = new WeakMap()

function emit(logger, level, event, fields = {}) {
  if (!logger) return
  try {
    const fn = logger[level]
    if (typeof fn === 'function') fn.call(logger, event, fields)
  } catch {
    // Diagnostics must never alter discovery behavior.
  }
}

function envValue(env, name) {
  if (!env || typeof env !== 'object') return undefined
  const wanted = name.toLowerCase()
  for (const key of Object.keys(env)) {
    if (key.toLowerCase() === wanted) return env[key]
  }
  return undefined
}

function stripQuotes(value) {
  const text = String(value ?? '').trim()
  if (text.length >= 2 && text.startsWith('"') && text.endsWith('"')) return text.slice(1, -1)
  return text
}

function uniquePaths(values) {
  const seen = new Set()
  const out = []
  for (const value of values) {
    const text = stripQuotes(value)
    if (!text) continue
    const resolved = path.resolve(text)
    const key = process.platform === 'win32' ? resolved.toLowerCase() : resolved
    if (seen.has(key)) continue
    seen.add(key)
    out.push(resolved)
  }
  return out
}

function unescapeVdf(value) {
  return String(value ?? '').replace(/\\(.)/g, '$1')
}

async function isFile(filePath) {
  try {
    return (await stat(filePath)).isFile()
  } catch {
    return false
  }
}

async function isDirectory(dirPath) {
  try {
    return (await stat(dirPath)).isDirectory()
  } catch {
    return false
  }
}

/** Clear the cached PowerShell probe (tests / diagnostics). */
export function clearWindowsProbeCache() {
  probeCache.clear()
}

/**
 * Query the real Known Folder Documents path and Steam registry roots.
 * Returns `{ documents: '', steamRoots: [] }` when PowerShell is unavailable.
 */
export function probeWindowsLocations(env = process.env) {
  const systemRoot = stripQuotes(envValue(env, 'SystemRoot') || envValue(env, 'WINDIR') || '')
  const executable = systemRoot
    ? path.join(systemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    : 'powershell.exe'
  if (probeCache.has(executable)) return probeCache.get(executable)

  const promise = (async () => {
    try {
      const encoded = Buffer.from(PROBE_SCRIPT, 'utf16le').toString('base64')
      const { stdout } = await execFileAsync(
        executable,
        ['-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded],
        { encoding: 'utf8', timeout: 8000, windowsHide: true, maxBuffer: 256 * 1024, env },
      )
      const parsed = JSON.parse(String(stdout).replace(/^\uFEFF/, '').trim())
      const steam = Array.isArray(parsed?.steam) ? parsed.steam : (parsed?.steam ? [parsed.steam] : [])
      return {
        documents: typeof parsed?.documents === 'string' ? parsed.documents : '',
        steamRoots: steam.filter((item) => typeof item === 'string' && item.trim()),
      }
    } catch (error) {
      return {
        documents: '',
        steamRoots: [],
        error: error instanceof Error ? `${error.name}: ${error.message}` : String(error),
      }
    }
  })()
  probeCache.set(executable, promise)
  return promise
}

async function runProbe(probe, env) {
  try {
    const result = await probe(env)
    return {
      documents: typeof result?.documents === 'string' ? result.documents : '',
      steamRoots: Array.isArray(result?.steamRoots) ? result.steamRoots : [],
      error: typeof result?.error === 'string' ? result.error : null,
    }
  } catch (error) {
    return {
      documents: '',
      steamRoots: [],
      error: error instanceof Error ? `${error.name}: ${error.message}` : String(error),
    }
  }
}

/** Candidate Documents folders, with the Known Folder result first. */
export async function discoverDocumentsDirectories({ env = process.env, probe = probeWindowsLocations } = {}) {
  const probed = await runProbe(probe, env)
  const raw = [probed.documents]
  const profile = envValue(env, 'USERPROFILE')
  if (profile) raw.push(path.join(profile, 'Documents'))
  const homeDrive = envValue(env, 'HOMEDRIVE')
  const homePath = envValue(env, 'HOMEPATH')
  if (homeDrive && homePath) raw.push(path.join(`${homeDrive}${homePath}`, 'Documents'))
  for (const name of ['OneDrive', 'OneDriveConsumer', 'OneDriveCommercial']) {
    const root = envValue(env, name)
    if (root) raw.push(path.join(root, 'Documents'))
  }
  if (!raw.some(Boolean)) raw.push(path.join(homedir(), 'Documents'))

  const existing = []
  for (const candidate of uniquePaths(raw)) {
    if (await isDirectory(candidate)) existing.push(candidate)
  }
  return existing
}

/**
 * Existing EU4 user-data directories.  An explicit `userDir` (or
 * EU4_USER_DIR) wins and suppresses automatic Documents candidates.
 */
export async function discoverUserDirectories({
  env = process.env,
  probe = probeWindowsLocations,
  userDir = null,
  logger = null,
} = {}) {
  const explicit = stripQuotes(userDir ?? envValue(env, 'EU4_USER_DIR') ?? '')
  if (explicit) {
    const resolved = [path.resolve(explicit)]
    emit(logger, 'debug', 'users.explicit', { directories: resolved })
    return resolved
  }

  const documents = await discoverDocumentsDirectories({ env, probe })
  const candidates = []
  for (const docsDir of documents) {
    for (const name of EU4_USER_DIR_NAMES) {
      candidates.push(path.join(docsDir, PARADOX_INTERACTIVE, name))
    }
  }
  const existing = []
  for (const candidate of uniquePaths(candidates)) {
    if (await isDirectory(candidate)) existing.push(candidate)
  }
  emit(logger, 'debug', 'users.resolved', { documents, directories: existing })
  return existing
}

/** Conventional Steam roots derived from environment variables, never a drive letter. */
export function conventionalSteamRoots(env = process.env) {
  const raw = []
  for (const name of ['ProgramFiles(x86)', 'ProgramFiles']) {
    const base = envValue(env, name)
    if (base) raw.push(path.join(base, 'Steam'))
  }
  const local = envValue(env, 'LOCALAPPDATA')
  if (local) {
    raw.push(path.join(local, 'Steam'))
    raw.push(path.join(local, 'Programs', 'Steam'))
  }
  return uniquePaths(raw)
}

/** Merge registry-derived and environment-derived Steam roots, keeping only existing directories. */
export async function discoverSteamRoots({
  env = process.env,
  probe = probeWindowsLocations,
  discoveredRoots = [],
} = {}) {
  const roots = []
  for (const candidate of uniquePaths([...discoveredRoots, ...conventionalSteamRoots(env)])) {
    if (await isDirectory(candidate)) roots.push(candidate)
  }
  return roots
}

/**
 * Parse `steamapps/libraryfolders.vdf` (modern `"path"` entries and the legacy
 * numeric entries).  Returns raw paths; existence checks happen later.
 */
export function parseLibraryFolders(text) {
  const clean = String(text ?? '').replace(/^\uFEFF/, '')
  const out = []
  const modern = /^\s*"path"\s+"((?:\\.|[^"\\])*)"/gim
  for (const match of clean.matchAll(modern)) {
    const value = unescapeVdf(match[1]).trim()
    if (value) out.push(value)
  }
  const legacy = /^\s*"\d+"\s+"((?:\\.|[^"\\])*)"/gm
  for (const match of clean.matchAll(legacy)) {
    const value = unescapeVdf(match[1]).trim()
    if (/^(?:[A-Za-z]:[\\/]|[\\/]{2})/.test(value)) out.push(value)
  }
  return uniquePaths(out)
}

/** Read `installdir` from a Steam appmanifest; returns null when absent/invalid. */
export function parseAppManifest(text) {
  const clean = String(text ?? '').replace(/^\uFEFF/, '')
  const match = /^\s*"installdir"\s+"((?:\\.|[^"\\])*)"/mi.exec(clean)
  if (!match) return null
  const installDir = unescapeVdf(match[1]).trim()
  if (!installDir || /^[A-Za-z]:/.test(installDir) || /[\\/]/.test(installDir)) return null
  return installDir
}

async function discoverSteamLayout({ env = process.env, probe = probeWindowsLocations } = {}) {
  const probed = await runProbe(probe, env)
  const roots = await discoverSteamRoots({ env, discoveredRoots: probed.steamRoots })
  const libraries = []
  for (const root of roots) {
    libraries.push(root)
    let text = ''
    try {
      text = await readFile(path.join(root, 'steamapps', 'libraryfolders.vdf'), 'utf8')
    } catch {
      // Older/custom Steam roots may not have the file; the root is still a library.
    }
    for (const library of parseLibraryFolders(text)) {
      if (await isDirectory(library)) libraries.push(library)
    }
  }
  return { steamRoots: roots, libraries: uniquePaths(libraries) }
}

/**
 * Candidate EU4 game directories from every discovered Steam library.
 * A candidate is accepted only when `common/defines.lua` is present.
 */
export async function discoverGameDirectories({ env = process.env, probe = probeWindowsLocations, logger = null } = {}) {
  const { libraries } = await discoverSteamLayout({ env, probe })
  const found = []
  for (const library of libraries) {
    const steamapps = path.join(library, 'steamapps')
    const manifestPath = path.join(steamapps, `appmanifest_${EU4_APP_ID}.acf`)
    let installDir = null
    let manifestError = null
    try {
      installDir = parseAppManifest(await readFile(manifestPath, 'utf8'))
    } catch (error) {
      manifestError = error?.code || String(error)
      // Missing manifest: still try the conventional folder below this library.
    }
    const candidate = path.join(steamapps, 'common', installDir || EU4_INSTALL_DIR_NAME)
    const valid = await isFile(path.join(candidate, 'common', 'defines.lua'))
    emit(logger, valid ? 'info' : 'debug', 'games.candidate', {
      library,
      manifest: manifestPath,
      manifestError,
      installDir: installDir || EU4_INSTALL_DIR_NAME,
      fromManifest: Boolean(installDir),
      candidate,
      valid,
    })
    if (valid) found.push(candidate)
  }
  return uniquePaths(found)
}

/**
 * Directories searched for saves: the user's local `save games` folder(s) plus
 * every Steam account's cloud mirror under each discovered Steam root.
 */
export async function discoverSaveDirectories({
  env = process.env,
  probe = probeWindowsLocations,
  userDir = null,
} = {}) {
  const localSaveDirs = []
  for (const userDirectory of await discoverUserDirectories({ env, probe, userDir })) {
    const saveDir = path.join(userDirectory, SAVE_GAMES_DIR_NAME)
    if (await isDirectory(saveDir)) localSaveDirs.push(saveDir)
  }

  const cloudSaveDirs = []
  const { steamRoots } = await discoverSteamLayout({ env, probe })
  for (const root of steamRoots) {
    let accounts = []
    try {
      accounts = await readdir(path.join(root, 'userdata'), { withFileTypes: true })
    } catch {
      continue
    }
    for (const account of accounts) {
      if (!account.isDirectory()) continue
      const saveDir = path.join(root, 'userdata', account.name, EU4_APP_ID, 'remote', SAVE_GAMES_DIR_NAME)
      if (await isDirectory(saveDir)) cloudSaveDirs.push(saveDir)
    }
  }
  return uniquePaths([...localSaveDirs, ...cloudSaveDirs])
}

/**
 * All top-level `.eu4` saves in local + Steam Cloud directories, newest first.
 * Temporary files are ignored; vanished/unreadable files are skipped.
 */
export async function discoverSaveFiles({ env = process.env, probe = probeWindowsLocations, userDir = null, logger = null } = {}) {
  const directories = await discoverSaveDirectories({ env, probe, userDir })
  const saves = []
  for (const directory of directories) {
    let entries = []
    try {
      entries = await readdir(directory, { withFileTypes: true })
    } catch {
      continue
    }
    for (const entry of entries) {
      if (!entry.isFile() || !/\.eu4$/i.test(entry.name) || /\.tmp$/i.test(entry.name)) continue
      const filePath = path.join(directory, entry.name)
      try {
        const info = await stat(filePath)
        saves.push({ path: filePath, mtimeMs: info.mtimeMs, size: info.size })
      } catch {
        // The game may have renamed/removed the file during enumeration.
      }
    }
  }
  saves.sort((left, right) => (right.mtimeMs - left.mtimeMs) || (left.path < right.path ? -1 : left.path > right.path ? 1 : 0))
  if (logger) {
    const newest = saves[0] ?? null
    const signature = newest
      ? `${newest.path}\u0000${newest.mtimeMs}\u0000${newest.size}\u0000${saves.length}`
      : `none\u0000${directories.join('\u0000')}`
    if (saveLogState.get(logger) !== signature) {
      saveLogState.set(logger, signature)
      if (newest) {
        emit(logger, 'info', 'saves.selected', {
          path: newest.path,
          mtimeMs: newest.mtimeMs,
          size: newest.size,
          candidates: saves.length,
          directories: directories.length,
        })
      } else {
        emit(logger, 'warn', 'saves.missing', { directories })
      }
    }
  }
  return saves
}

/**
 * Collect (and optionally log) one complete discovery report for diagnostics.
 * Secrets/credentials are never read; only directory discovery metadata is
 * returned so it can be written into a support bundle or startup log.
 */
export async function collectPathSummary({ env = process.env, probe = probeWindowsLocations, userDir = null, logger = null } = {}) {
  const probed = await runProbe(probe, env)
  const documents = await discoverDocumentsDirectories({ env, probe })
  const users = await discoverUserDirectories({ env, probe, userDir })
  const layout = await discoverSteamLayout({ env, probe })
  const games = await discoverGameDirectories({ env, probe, logger })
  const saveDirectories = await discoverSaveDirectories({ env, probe, userDir })
  const saves = await discoverSaveFiles({ env, probe, userDir, logger })
  const report = {
    generatedAt: new Date().toISOString(),
    platform: process.platform,
    explicitUserDir: Boolean(userDir || envValue(env, 'EU4_USER_DIR')),
    knownFolder: {
      documents: probed.documents || null,
      error: probed.error || null,
      registrySteamRoots: probed.steamRoots,
    },
    documents,
    userDirectories: users,
    steamRoots: layout.steamRoots,
    steamLibraries: layout.libraries,
    gameDirectories: games,
    saveDirectories,
    saves: saves.slice(0, 20),
    selectedSave: saves[0]?.path ?? null,
    totalSavesFound: saves.length,
  }
  if (logger) {
    emit(logger, probed.error ? 'warn' : 'info', 'discovery.probe', {
      documents: probed.documents || null,
      registrySteamRoots: probed.steamRoots,
      error: probed.error || null,
    })
    emit(logger, 'info', 'discovery.resolved', {
      documents,
      userDirectories: users,
      steamRoots: layout.steamRoots,
      steamLibraries: layout.libraries,
      gameDirectories: games,
      saveDirectories,
      selectedSave: report.selectedSave,
      totalSavesFound: report.totalSavesFound,
    })
  }
  return report
}

export { isDirectory, isFile }
