/**
 * Country-name localisation for the standalone coalition service.
 *
 * Default behaviour: use the Chinese country-name strings shipped by the
 * Chinese localisation mod(s) enabled in the user's EU4 playset.  When no such
 * mod is enabled/found (or it contains no readable Chinese country strings) the
 * caller falls back to the game's English localisation.
 *
 * Two localisation encodings are understood:
 *   - plain UTF-8 Paradox localisation (` TUR:0 "Ottomans"`), and
 *   - the legacy "Harmony"/CN-mod three-byte encoding used by the installed
 *     `Chinese Language Mod for 1.37` (utf-8 file whose values contain C1
 *     control prefixes U+0010..U+0013 followed by two CP1252-mapped bytes).
 *
 * Everything here is read-only: game and mod files are never modified.
 */

import { readFile, readdir } from 'node:fs/promises'
import { homedir } from 'node:os'
import path from 'node:path'

export const PARADOX_USER_SUBDIR = ['Documents', 'Paradox Interactive', 'Europa Universalis IV']

/** Default EU4 user directory (save games, mod descriptors, dlc_load.json). */
export function defaultUserDirectory() {
  return path.join(homedir(), ...PARADOX_USER_SUBDIR)
}

const TAG_RE = /^[A-Z0-9]{3}$/
const CJK_RE = /[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]/u
const LEGACY_MARKER_RE = /[\u0010-\u0013]/

// Localisation files that hold country names themselves.  Only these files
// may contribute arbitrary 3-character keys; other expansions' files are
// filtered against the game's declared country-tag registry so unrelated
// three-letter tokens (ADM, AGE, ...) can never become "country names".
const PRIMARY_COUNTRY_FILES = new Set([
  'countries_l_english.yml',
  'country_l_english.yml',
  'countries_l_simp_chinese.yml',
  'country_l_simp_chinese.yml',
  'countries_l_chinese.yml',
  'country_l_chinese.yml',
])

// Three-letter keys in the expansion localisation files that are ordinary UI
// words / government ranks rather than country tags (e.g. ADM "Administrative",
// CAR "Tsar", AND "and").  The base game and the CN mod have the same 1052
// uppercase three-character keys; excluding these 23 leaves the 1029 real
// country-name keys (974 registered tags, 5 legacy tags in the countries file
// and 50 dynamic/DLC tags such as EY0, AV0, AYB, FB1).  Keys registered in
// common/country_tags are always accepted regardless of this list.
const NON_COUNTRY_3CHAR_KEYS = new Set([
  'ADM', 'AGE', 'AND', 'APU', 'ART', 'BEY', 'CAH', 'CAR', 'CAV', 'DEY', 'DIP',
  'HAS', 'INF', 'JAM', 'MIL', 'PTI', 'REQ', 'REX', 'TAX', 'THE', 'WON', 'YES',
  'ZEN',
])

function isCountryNameKey(key, knownTags) {
  return knownTags.has(key) || !NON_COUNTRY_3CHAR_KEYS.has(key)
}

// The CN mod in use overrides *_l_english.yml with Chinese text; plain
// simplified-Chinese files are accepted too for other Chinese mods.
const CHINESE_LOCALE_SUFFIXES = ['_l_english.yml', '_l_simp_chinese.yml', '_l_chinese.yml']
const ENGLISH_LOCALE_SUFFIX = '_l_english.yml'

// ---------------------------------------------------------------------------
// Legacy CN-mod encoding
// ---------------------------------------------------------------------------

/**
 * CP1252 codepoint -> original byte.  The mod stores bytes >= 0x80 by decoding
 * them as Windows-1252 and re-encoding as UTF-8, so reading the file back as
 * UTF-8 and reversing that table recovers the original byte stream.
 */
const CP1252_REVERSE = (() => {
  const decoder = new TextDecoder('windows-1252')
  const map = new Map()
  for (let byte = 0; byte < 256; byte += 1) {
    const ch = decoder.decode(Uint8Array.of(byte))
    map.set(ch.codePointAt(0), byte)
  }
  return map
})()

/** True when the string already contains a CJK ideograph. */
export function containsCjk(value) {
  return typeof value === 'string' && CJK_RE.test(value)
}

/** True when a raw localisation value uses the legacy CN-mod encoding. */
export function isLegacyLocalisationValue(raw) {
  return typeof raw === 'string' && LEGACY_MARKER_RE.test(raw)
}

/**
 * Decode one legacy-encoded localisation value.
 *
 * Byte layout per character: prefix byte p in 0x10..0x13, then low and high
 * bytes.  p bit 0 means the stored low byte is original low + 0x0E; p bit 1
 * means the stored high byte is original high - 0x09.  With p = 0x10 the two
 * data bytes are simply the UTF-16LE code unit of the character.  ASCII bytes
 * (and 0xA7 section signs etc.) pass through unchanged.
 *
 * Returns null when the value is malformed.  Values that do not carry a legacy
 * marker are returned unchanged (plain UTF-8 localisation).
 */
export function decodeLegacyLocalisationValue(raw) {
  if (typeof raw !== 'string') return null
  if (!isLegacyLocalisationValue(raw)) return raw

  const bytes = []
  for (const ch of raw) {
    const byte = CP1252_REVERSE.get(ch.codePointAt(0))
    if (byte === undefined) return null
    bytes.push(byte)
  }

  let out = ''
  for (let i = 0; i < bytes.length;) {
    const first = bytes[i]
    if (first >= 0x10 && first <= 0x13) {
      if (i + 2 >= bytes.length) return null
      let low = bytes[i + 1]
      let high = bytes[i + 2]
      if (first & 1) low = (low - 0x0e) & 0xff
      if (first & 2) high = (high + 0x09) & 0xff
      out += String.fromCharCode((high << 8) | low)
      i += 3
    } else {
      // A stray control byte at top level means the byte stream is corrupt.
      if (first < 0x20 || (first >= 0x7f && first <= 0x9f)) return null
      out += String.fromCharCode(first)
      i += 1
    }
  }
  // Decoded names must not contain leftover C0/C1 control characters.
  if (/[\u0000-\u001f\u007f-\u009f]/.test(out)) return null
  return out
}

/** Decode a stored value whether it is plain UTF-8 or legacy-encoded. */
export function decodeLocalisationValue(raw) {
  return decodeLegacyLocalisationValue(raw)
}

// ---------------------------------------------------------------------------
// Parsing and file discovery
// ---------------------------------------------------------------------------

/**
 * Parse the `KEY:digits "value"` lines of a Paradox localisation file.
 * Returns a Map of the first occurrence of each key.
 */
export function parseLocalisationText(text) {
  const entries = new Map()
  if (typeof text !== 'string') return entries
  for (const line of text.replace(/^\uFEFF/, '').split(/\r?\n/)) {
    const match = /^\s*([A-Za-z0-9_]+):\d*\s+"(.*)"\s*(?:#.*)?$/.exec(line)
    if (!match) continue
    if (!entries.has(match[1])) entries.set(match[1], match[2])
  }
  return entries
}

function isChineseLocaleFile(name) {
  const lower = name.toLowerCase()
  return CHINESE_LOCALE_SUFFIXES.some((suffix) => lower.endsWith(suffix))
}

function isEnglishLocaleFile(name) {
  return name.toLowerCase().endsWith(ENGLISH_LOCALE_SUFFIX)
}

async function listLocalisationFiles(locDir) {
  try {
    const entries = await readdir(locDir, { withFileTypes: true })
    return entries
      .filter((entry) => entry.isFile() && /\.yml$/i.test(entry.name))
      .map((entry) => entry.name)
      .sort((a, b) => a.localeCompare(b))
  } catch {
    return []
  }
}

/** Read the `KEY = "..."` assignments of a country-tag registry directory. */
async function readCountryTagRegistry(rootDir) {
  const tags = new Set()
  if (!rootDir) return tags
  const dir = path.join(rootDir, 'common', 'country_tags')
  let entries
  try {
    entries = await readdir(dir, { withFileTypes: true })
  } catch {
    return tags
  }
  for (const entry of entries) {
    if (!entry.isFile() || !entry.name.toLowerCase().endsWith('.txt')) continue
    let text
    try {
      text = await readFile(path.join(dir, entry.name), 'utf8')
    } catch {
      continue
    }
    for (const line of text.split(/\r?\n/)) {
      const match = /^\s*([A-Z0-9]{3})\s*=/.exec(line)
      if (match) tags.add(match[1])
    }
  }
  return tags
}

async function readKnownCountryTags(gameDir, mods = []) {
  const tags = await readCountryTagRegistry(gameDir)
  for (const mod of mods) {
    const extra = await readCountryTagRegistry(mod.path)
    for (const tag of extra) tags.add(tag)
  }
  return tags
}

/**
 * Upper-case 3-character localisation keys the base game itself uses for
 * country names (all English localisation files minus the non-country UI
 * words).  This is the allow-list for country-name keys a Chinese mod may
 * contribute beyond the tags registered in common/country_tags: it keeps
 * dynamic/DLC names such as EY0/AV0/OUT but rejects arbitrary three-letter
 * tokens from other mod lines.
 */
async function readBaseCountryNameKeys(gameDir) {
  const keys = new Set()
  if (!gameDir) return keys
  const locDir = path.join(gameDir, 'localisation')
  const files = (await listLocalisationFiles(locDir)).filter(isEnglishLocaleFile)
  for (const filename of files) {
    let text
    try {
      text = await readFile(path.join(locDir, filename), 'utf8')
    } catch {
      continue
    }
    for (const [key] of parseLocalisationText(text)) {
      if (TAG_RE.test(key) && !NON_COUNTRY_3CHAR_KEYS.has(key)) keys.add(key)
    }
  }
  return keys
}

// ---------------------------------------------------------------------------
// Enabled mods (Documents/.../dlc_load.json + mod/*.mod descriptors)
// ---------------------------------------------------------------------------

function parseModDescriptor(text) {
  const clean = String(text ?? '').replace(/^\uFEFF/, '')
  const pathMatch = /^\s*path\s*=\s*"([^"]+)"/m.exec(clean)
  const nameMatch = /^\s*name\s*=\s*"([^"]*)"/m.exec(clean)
  return {
    path: pathMatch ? pathMatch[1] : null,
    name: nameMatch ? nameMatch[1] : '',
  }
}

/**
 * Resolve enabled mods from `dlc_load.json` in load order.
 * Missing descriptors, removed mod directories and malformed JSON are all
 * non-fatal: they simply yield fewer/zero mods so callers fall back to English.
 */
export async function readEnabledMods(userDir) {
  if (!userDir) return []
  let raw
  try {
    raw = await readFile(path.join(userDir, 'dlc_load.json'), 'utf8')
  } catch {
    return []
  }
  let parsed
  try {
    parsed = JSON.parse(raw.replace(/^\uFEFF/, ''))
  } catch {
    return []
  }
  const enabled = Array.isArray(parsed?.enabled_mods) ? parsed.enabled_mods : []
  const mods = []
  for (const entry of enabled) {
    if (typeof entry !== 'string' || !entry.trim()) continue
    const descriptorPath = path.isAbsolute(entry) ? entry : path.resolve(userDir, entry)
    let text
    try {
      text = await readFile(descriptorPath, 'utf8')
    } catch {
      continue
    }
    const descriptor = parseModDescriptor(text)
    if (!descriptor.path) continue
    const modPath = path.isAbsolute(descriptor.path)
      ? path.resolve(descriptor.path)
      : path.resolve(userDir, descriptor.path)
    mods.push({ name: descriptor.name, path: modPath, descriptorPath })
  }
  return mods
}

// ---------------------------------------------------------------------------
// Chinese names from enabled mods
// ---------------------------------------------------------------------------

/**
 * Read the Chinese country names contributed by one enabled mod.
 * Returns null when the mod does not provide any Chinese country string.
 */
async function readModChineseNames(mod, allowedKeys) {
  const locDir = path.join(mod.path, 'localisation')
  const files = (await listLocalisationFiles(locDir)).filter(isChineseLocaleFile)
  if (files.length === 0) return null
  // Country-name files first so their values take precedence over other files.
  files.sort((a, b) => {
    const ap = PRIMARY_COUNTRY_FILES.has(a.toLowerCase()) ? 0 : 1
    const bp = PRIMARY_COUNTRY_FILES.has(b.toLowerCase()) ? 0 : 1
    return ap - bp || a.localeCompare(b)
  })

  const primary = new Map()
  const secondary = new Map()
  let chineseSignals = 0
  for (const filename of files) {
    let text
    try {
      text = await readFile(path.join(locDir, filename), 'utf8')
    } catch {
      continue
    }
    const isPrimary = PRIMARY_COUNTRY_FILES.has(filename.toLowerCase())
    for (const [key, rawValue] of parseLocalisationText(text)) {
      if (!TAG_RE.test(key)) continue
      if (!allowedKeys.has(key)) continue
      const decoded = decodeLocalisationValue(rawValue)
      if (typeof decoded !== 'string') continue
      const value = decoded.trim()
      if (!value) continue
      const isChinese = containsCjk(value)
      if (isChinese) chineseSignals += 1
      if (isPrimary) {
        if (!primary.has(key)) primary.set(key, value)
      } else if (isChinese && !secondary.has(key)) {
        secondary.set(key, value)
      }
    }
  }
  if (chineseSignals === 0) return null

  const names = {}
  for (const [key, value] of primary) names[key] = value
  for (const [key, value] of secondary) {
    if (!(key in names)) names[key] = value
  }
  return names
}

/**
 * Chinese country names from all enabled mods that supply them.  Later mods in
 * dlc_load order override earlier ones.  Returns {} when the Chinese mod is not
 * enabled, missing, unreadable, or yields no Chinese strings.
 */
export async function loadChineseCountryNames(gameDir, options = {}) {
  const userDir = options.userDir ?? process.env.EU4_USER_DIR ?? defaultUserDirectory()
  const mods = options.mods ?? await readEnabledMods(userDir)
  if (!mods || mods.length === 0) return {}
  const [knownTags, baseNameKeys] = await Promise.all([
    readKnownCountryTags(gameDir, mods),
    readBaseCountryNameKeys(gameDir),
  ])
  const allowedKeys = new Set([...knownTags, ...baseNameKeys])
  const names = {}
  for (const mod of mods) {
    const fromMod = await readModChineseNames(mod, allowedKeys)
    if (fromMod) Object.assign(names, fromMod)
  }
  return names
}

// ---------------------------------------------------------------------------
// English fallback names from the game installation
// ---------------------------------------------------------------------------

/**
 * English country names from the base game's `localisation/*_l_english.yml`.
 * Country-name files contribute every 3-character key; the remaining
 * expansion files only contribute keys declared in `common/country_tags`.
 */
export async function loadEnglishCountryNames(gameDir) {
  if (!gameDir) return {}
  const locDir = path.join(gameDir, 'localisation')
  const files = (await listLocalisationFiles(locDir)).filter(isEnglishLocaleFile)
  if (files.length === 0) return {}
  files.sort((a, b) => {
    const ap = PRIMARY_COUNTRY_FILES.has(a.toLowerCase()) ? 0 : 1
    const bp = PRIMARY_COUNTRY_FILES.has(b.toLowerCase()) ? 0 : 1
    return ap - bp || a.localeCompare(b)
  })
  const knownTags = await readCountryTagRegistry(gameDir)
  const names = {}
  for (const filename of files) {
    let text
    try {
      text = await readFile(path.join(locDir, filename), 'utf8')
    } catch {
      continue
    }
    for (const [key, rawValue] of parseLocalisationText(text)) {
      if (!TAG_RE.test(key) || key in names) continue
      if (!isCountryNameKey(key, knownTags)) continue
      const value = decodeLocalisationValue(rawValue)
      if (typeof value === 'string' && value.trim()) names[key] = value
    }
  }
  return names
}

// ---------------------------------------------------------------------------
// Public default: Chinese when available, English otherwise (per tag too)
// ---------------------------------------------------------------------------

/**
 * Resolve country display names.
 *
 * @param {string|null} gameDir EU4 installation directory (English fallback).
 * @param {{userDir?: string, mods?: object[]}} [options]
 * @returns {Promise<Record<string,string>>} tag -> name.  Chinese mod strings
 *   override English names tag by tag; any tag missing from the Chinese mod
 *   keeps its English name.  With no usable Chinese mod this is exactly the
 *   English map (or {} when the game localisation cannot be read).
 */
export async function loadCountryNames(gameDir, options = {}) {
  const english = await loadEnglishCountryNames(gameDir).catch(() => ({}))
  let chinese = {}
  try {
    chinese = await loadChineseCountryNames(gameDir, options)
  } catch {
    // An unreadable/corrupt localisation mod must never break the analysis:
    // simply keep the English names loaded above.
    chinese = {}
  }
  return { ...english, ...chinese }
}
