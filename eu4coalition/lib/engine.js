/**
 * Stateful coalition-snapshot engine for the standalone local service.
 *
 * Responsibilities:
 *   - decode the save with rakaly when it appears/changes (mtime + size),
 *   - keep a small projection of the last decoded save (projection.js),
 *   - periodically re-capture the runtime bridge (S cache / G4 inputs) and
 *     re-run analyzeDecodedSave on projection + names + fresh runtime without
 *     re-running rakaly,
 *   - fall back to the save-only analysis when the game is gone or the bridge
 *     fails (G4 returns to "pending"), without ever crashing,
 *   - serve the last good snapshot immediately while a refresh is running.
 *
 * decode / runtime work is serialized through an async queue, so a slow
 * rakaly run and a runtime capture can never overlap.  HTTP callers only wait
 * when they explicitly ask for `force` (or when no snapshot exists yet).
 */

import { stat } from 'node:fs/promises'
import path from 'node:path'

import { analyzeDecodedSave, repairMojibake } from './analyze.js'
import { decodeSave, resolveSavePath, resolveGameDir, loadCountryNames } from './save-source.js'
import { projectSaveForRuntime, runtimeInputsFor } from './projection.js'
import { isEu4Running as defaultIsEu4Running } from './game-process.js'

export const RUNTIME_UNAVAILABLE = Object.freeze({ available: false, error: 'RUNTIME_UNAVAILABLE' })

/** Same stable error-code mapping as the plugin's host route. */
export function classifySaveError(error) {
  const raw = error instanceof Error ? error.message : String(error ?? '')
  if (/正在写入/.test(raw)) return 'SAVE_WRITING'
  if (/未找到存档|没有 \.eu4/.test(raw)) return 'NO_SAVE_FILES'
  if (/ENOENT|no such file/i.test(raw)) return 'SAVE_NOT_FOUND'
  return 'READ_FAILED'
}

export function errorMessage(error) {
  return error instanceof Error ? error.message : String(error ?? '')
}

function nonNegativeInt(value, fallback) {
  const n = Number(value)
  return Number.isFinite(n) && n >= 0 ? Math.trunc(n) : fallback
}

// Normalized save identity used by the failure backoff.  A missing path or
// mtime/size stays null so resolve/stat errors can be recorded as candidates
// too, without ever borrowing the last committed snapshot's identity.
function saveCandidate(value) {
  return {
    savePath: typeof value?.savePath === 'string' ? value.savePath : null,
    mtimeMs: Number.isFinite(value?.mtimeMs) ? value.mtimeMs : null,
    size: Number.isFinite(value?.size) ? value.size : null,
  }
}

function sameSaveCandidate(left, right) {
  return left.savePath === right.savePath
    && left.mtimeMs === right.mtimeMs
    && left.size === right.size
}

function publicRuntime(runtime) {
  return {
    available: true,
    capturedAt: runtime.capturedAt ?? null,
    pid: runtime.pid ?? null,
    warnings: Array.isArray(runtime.warnings) ? runtime.warnings : [],
  }
}

// ---------------------------------------------------------------------------
// UI-only metadata (top-level `ui`).
//
// This is presentation sugar derived from the same projection/runtime/names
// the analysis uses.  It deliberately does NOT feed analyzeDecodedSave and
// cannot change any gate, blocker share, decision or probability.
// ---------------------------------------------------------------------------

/** Special EU4 tags that exist in `countries` but are never a real country. */
export const NON_COUNTRY_TAGS = Object.freeze(['---', 'REB', 'PIR', 'NAT'])
const NON_COUNTRY_TAG_SET = new Set(NON_COUNTRY_TAGS)
const COUNTRY_TAG_RE = /^[A-Z0-9]{3}$/
const WORLD_STRENGTH_TOP_N = 10

// Same tag reader as analyze.js / power.js.
function cleanTag(value) {
  if (typeof value === 'string') {
    const tag = value.trim()
    return COUNTRY_TAG_RE.test(tag) ? tag : null
  }
  if (value && typeof value === 'object') return cleanTag(value.country ?? value.tag ?? value.id ?? null)
  return null
}

function tagList(value) {
  const list = value === undefined || value === null ? [] : (Array.isArray(value) ? value : [value])
  return [...new Set(list.map(cleanTag).filter(Boolean))]
}

// Display name priority: localisation names map (English) -> displayed_name /
// name in the save -> raw tag.  Domestic names get the same mojibake repair
// that analyze.js applies to its display names.
function uiTagName(tag, country, names) {
  const named = names?.[tag] ?? (typeof names?.get === 'function' ? names.get(tag) : undefined)
  if (named) return String(named)
  const domestic = country?.displayed_name ?? country?.name
  if (typeof domestic === 'string' && domestic.length > 0) return repairMojibake(domestic)
  return tag
}

/**
 * Build the top-level `ui` object for a snapshot.
 *
 *   playerAtWarWith : tags from countries[player].current_at_war_with (save order,
 *                     deduped; a single string / {country|tag|id} entries work too)
 *   worldStrengthTop: top 10 real countries by positive runtime.cacheByTag value,
 *                     descending (ties by tag), as [{ tag, name, value }].
 *                     Non-countries (REB/PIR/NAT/---) are excluded.  Without a
 *                     runtime/cacheByTag the list is empty.
 *
 * @param {object} projection projected save (projection.js) or any object with
 *   `countries` / `player` / `players_countries`.
 * @param {Record<string,string>|Map<string,string>} [names]
 * @param {object|null} [runtime] captureRuntime output (or null when unavailable)
 */
export function buildUiMetadata(projection, names = {}, runtime = null) {
  const countries = projection && projection.countries && typeof projection.countries === 'object'
    ? projection.countries
    : {}
  // analyze.js: cleanTag(save.player) ?? tags(save.players_countries).at(-1)
  const playerTag = cleanTag(projection?.player) ?? tagList(projection?.players_countries).at(-1) ?? null
  const player = playerTag ? countries[playerTag] : null
  const playerAtWarWith = player && typeof player === 'object' ? tagList(player.current_at_war_with) : []

  const worldStrengthTop = []
  const playerVisionStrengthTop = []
  const cacheByTag = runtime && runtime.available !== false ? runtime.cacheByTag : null
  if (cacheByTag && typeof cacheByTag === 'object') {
    const ranked = []
    for (const [tag, country] of Object.entries(countries)) {
      // Must be a real-country key present in the save, not just a cache tag.
      if (!COUNTRY_TAG_RE.test(tag) || NON_COUNTRY_TAG_SET.has(tag)) continue
      if (!country || typeof country !== 'object' || Array.isArray(country)) continue
      if (!Object.prototype.hasOwnProperty.call(cacheByTag, tag)) continue
      const numeric = Number(cacheByTag[tag])
      if (!Number.isFinite(numeric)) continue
      // power.js S() uses truncated integers; only strictly positive values
      // are shown in the UI ranking.
      const value = Math.trunc(numeric)
      if (!(value > 0)) continue
      ranked.push({ tag, value })
    }
    ranked.sort((a, b) => (b.value - a.value) || (a.tag < b.tag ? -1 : a.tag > b.tag ? 1 : 0))
    const toEntry = (entry) => ({
        tag: entry.tag,
        name: uiTagName(entry.tag, countries[entry.tag], names),
        value: entry.value,
      })
    for (const entry of ranked.slice(0, WORLD_STRENGTH_TOP_N)) {
      worldStrengthTop.push(toEntry(entry))
    }
    // "玩家视野内" nations: at least one visible/discovered province or a
    // diplomatic contact with the player.  `playerVisionTags` is a top-level
    // projection field computed from the decoded save; when it is absent or
    // empty (hand-built projections / older callers / observer save without a
    // valid player) every ranked country counts as visible so the new list
    // degrades gracefully to the global one instead of going blank.
    const visionList = Array.isArray(projection?.playerVisionTags)
      ? projection.playerVisionTags.filter((tag) => typeof tag === 'string')
      : []
    const visionTags = visionList.length > 0 ? new Set(visionList) : null
    const visionRanked = visionTags ? ranked.filter((entry) => visionTags.has(entry.tag)) : ranked
    for (const entry of visionRanked.slice(0, WORLD_STRENGTH_TOP_N)) {
      playerVisionStrengthTop.push(toEntry(entry))
    }
  }
  return { playerAtWarWith, worldStrengthTop, playerVisionStrengthTop }
}

export class CoalitionEngine {
  constructor(options = {}) {
    this.getConfig = options.getConfig ?? (() => ({}))
    this.getRuntime = options.getRuntime ?? null
    this.runtimeFixture = options.runtimeFixture ?? null
    this.runtimeMs = nonNegativeInt(options.runtimeMs, 5000)
    this.pollMs = nonNegativeInt(options.pollMs, 1000)
    // Failure retry pacing (internal/test options; no CLI flags exist for
    // these).  The n-th consecutive failure waits base * 2^(n-1), capped at
    // max; both are evaluated against this.now().
    this.saveBackoffBaseMs = nonNegativeInt(options.saveBackoffBaseMs, 1000)
    this.saveBackoffMaxMs = nonNegativeInt(options.saveBackoffMaxMs, 30000)
    this.runtimeBackoffBaseMs = nonNegativeInt(options.runtimeBackoffBaseMs, 5000)
    this.runtimeBackoffMaxMs = nonNegativeInt(options.runtimeBackoffMaxMs, 30000)
    this.log = options.log ?? (() => {})
    this.errorLog = options.errorLog ?? this.log
    this.runtimeLog = options.runtimeLog ?? this.log
    this.now = options.now ?? (() => Date.now())
    this.deps = {
      resolveSavePath: options.resolveSavePath ?? resolveSavePath,
      resolveGameDir: options.resolveGameDir ?? resolveGameDir,
      loadCountryNames: options.loadCountryNames ?? loadCountryNames,
      decodeSave: options.decodeSave ?? decodeSave,
      isGameRunning: options.isGameRunning ?? defaultIsEu4Running,
      stat: options.stat ?? stat,
    }

    // Published state
    this.lastGood = null
    this.lastError = null
    this.saveStaleError = null
    this.lastRuntimeError = null
    this.initialSettled = false
    this.refreshing = false

    // Save identity of the projection currently held
    this.projection = null
    this.names = null
    this.savePath = null
    this.mtimeMs = null
    this.size = null
    this.decodeMs = 0

    // Bookkeeping (also asserted by tests)
    this.decodeCount = 0
    this.runtimeAttemptCount = 0
    this.runtimeCaptureCount = 0
    this.runtimeRefreshCount = 0
    this.queueDepth = 0

    this.#tail = Promise.resolve()
    this.#namesCache = new Map()
    this.#started = false
    this.#stopped = false
    this.#pollTimer = null
    this.#runtimeTimer = null
    this.#polling = false
    this.#loggedStale = null
    this.#loggedRuntimeAvailable = null
    this.#loggedRuntimeKey = null
    this.#loggedRuntimeWarnings = null
    this.#pendingSave = false
    this.#saveFailure = null
    this.#runtimeFailures = 0
    this.#runtimeNextAllowedAt = 0
  }

  #tail
  #namesCache
  #started
  #stopped
  #pollTimer
  #runtimeTimer
  #polling
  #loggedStale
  #loggedRuntimeAvailable
  #loggedRuntimeKey
  #loggedRuntimeWarnings
  #pendingSave
  #saveFailure
  #runtimeFailures
  #runtimeNextAllowedAt

  /** True when runtime capture is enabled at all (--no-runtime / --runtime-ms 0 disable it). */
  get runtimeEnabled() {
    return this.runtimeMs > 0 && (typeof this.getRuntime === 'function' || this.runtimeFixture !== null)
  }

  // Read-only diagnostics (also meaningful with an injected fake `now`).
  get saveFailureCount() {
    return this.#saveFailure?.count ?? 0
  }

  get saveNextAllowedAt() {
    return this.#saveFailure?.nextAllowedAt ?? 0
  }

  get runtimeFailureCount() {
    return this.#runtimeFailures
  }

  get runtimeNextAllowedAt() {
    return this.#runtimeNextAllowedAt
  }

  get savePending() {
    return this.#pendingSave
  }

  hasSnapshot() {
    return Boolean(this.lastGood)
  }

  /** No queued/running work, stat check, pending save or rakaly decode in flight. */
  isIdle() {
    return this.queueDepth === 0 && !this.refreshing && !this.#polling && !this.#pendingSave
  }

  /** Serialize a unit of work behind everything already queued. */
  #enqueue(fn) {
    this.queueDepth += 1
    const run = this.#tail.then(async () => {
      try {
        return await fn()
      } finally {
        this.queueDepth -= 1
        // Once the exclusive queue is truly free, re-stat a pending save
        // change before the next periodic runtime capture gets a chance to
        // occupy the queue again.  The check itself is not enqueued.
        if (this.queueDepth === 0) this.#maybeProcessPendingSave()
      }
    })
    this.#tail = run.then(() => undefined, () => undefined)
    return run
  }

  #backoffDelay(failures, baseMs, maxMs) {
    const exponent = Math.min(60, Math.max(0, failures - 1))
    return Math.min(maxMs, baseMs * (2 ** exponent))
  }

  #saveRetryCooling(candidate) {
    const failure = this.#saveFailure
    if (!failure || !sameSaveCandidate(failure, candidate)) return false
    return this.now() < failure.nextAllowedAt
  }

  #recordSaveFailure(candidate, reset = false) {
    const normalized = saveCandidate(candidate)
    const previous = this.#saveFailure
    // A manual force attempt starts a fresh failure chain when it fails (the
    // approved OPT-07 contract: mtime/size/path change, manual force=1 or
    // success all reset the consecutive-failure backoff).  Ordinary automatic
    // attempts keep escalating for the same candidate.
    const count = reset || !previous || !sameSaveCandidate(previous, normalized)
      ? 1
      : previous.count + 1
    this.#saveFailure = {
      ...normalized,
      count,
      nextAllowedAt: this.now() + this.#backoffDelay(count, this.saveBackoffBaseMs, this.saveBackoffMaxMs),
    }
  }

  #recordRuntimeOutcome(status) {
    if (status === 'captured' || status === 'not-running') {
      this.#runtimeFailures = 0
      this.#runtimeNextAllowedAt = 0
    } else if (status === 'failed') {
      this.#runtimeFailures += 1
      this.#runtimeNextAllowedAt = this.now()
        + this.#backoffDelay(this.#runtimeFailures, this.runtimeBackoffBaseMs, this.runtimeBackoffMaxMs)
    }
    // 'disabled' leaves any prior bookkeeping untouched.
  }

  #runtimeRetryCooling() {
    return this.#runtimeFailures > 0 && this.now() < this.#runtimeNextAllowedAt
  }

  #startPollCheck() {
    if (!this.#started || this.#stopped || this.#polling) return
    this.#polling = true
    this.#pollCheck()
      .catch((error) => { this.lastError = error })
      .finally(() => {
        this.#polling = false
        this.#maybeProcessPendingSave()
      })
  }

  #maybeProcessPendingSave() {
    if (!this.#pendingSave || !this.#started || this.#stopped) return
    if (this.queueDepth > 0 || this.#polling) return
    // The initial refresh's settling callback calls this again once the very
    // first attempt/result is known.
    if (!this.lastGood && !this.initialSettled) return
    this.#startPollCheck()
  }

  // Runtime ticks are cheap to skip; they only run when the exclusive queue
  // is free and no save refresh is pending (the pending save check has
  // priority).  A tick that arrives during a decode/capture is dropped and
  // the next interval tries again.  Failed attempts wait for their bounded
  // backoff instead of retrying on every tick.
  #onRuntimeTimer() {
    if (!this.#started || this.#stopped || this.queueDepth > 0) return
    if (this.#pendingSave) return
    if (this.#runtimeRetryCooling()) return
    this.#enqueue(() => this.#refreshRuntime()).catch((error) => {
      // Non-forced work never throws when a last-good snapshot exists; when
      // none exists the error stays in lastError for the next 503 response.
      this.lastError = error
    })
  }

  // The save stat check is filesystem work and is NOT part of the exclusive
  // queue, so it keeps observing saves while a long runtime capture, decode
  // or force refresh holds the queue.  Only an actual decode is queued; while
  // the queue is busy a changed save only sets the single pending marker.
  #onPollTimer() {
    this.#startPollCheck()
  }

  start() {
    if (this.#started) return this.ready
    this.#started = true
    this.#stopped = false
    this.ready = this.#enqueue(() => this.#refreshSave())
      .catch((error) => {
        // Recorded in lastError by #refreshSave; the HTTP layer maps it to a
        // 503 until a later poll/force call succeeds.
        this.lastError = error
      })
      .finally(() => {
        this.initialSettled = true
        this.#maybeProcessPendingSave()
      })
    if (this.pollMs > 0) {
      this.#pollTimer = setInterval(() => this.#onPollTimer(), this.pollMs)
    }
    if (this.runtimeEnabled) {
      this.#runtimeTimer = setInterval(() => this.#onRuntimeTimer(), Math.max(1, this.runtimeMs))
    }
    return this.ready
  }

  stop() {
    this.#stopped = true
    this.#pendingSave = false
    if (this.#pollTimer) clearInterval(this.#pollTimer)
    if (this.#runtimeTimer) clearInterval(this.#runtimeTimer)
    this.#pollTimer = null
    this.#runtimeTimer = null
  }

  /**
   * Public snapshot access.
   *   force=false: last good snapshot immediately; if none yet, wait for the
   *                initial load to settle, then succeed or throw lastError.
   *   force=true : queue a brand-new decode (+ runtime attempt) and wait for
   *                it.  On failure with a previous good snapshot the stale
   *                snapshot is returned; with none, lastError is thrown.
   */
  async getSnapshot(force = false) {
    if (force) {
      try {
        await this.#enqueue(() => this.#refreshSave(true))
      } catch (error) {
        this.lastError = error
      }
      return this.#current()
    }
    if (this.lastGood) return this.#current()
    if (!this.initialSettled) await this.ready
    if (this.lastGood) return this.#current()
    throw this.lastError ?? new Error('snapshot unavailable')
  }

  #current() {
    if (!this.lastGood) throw this.lastError ?? new Error('snapshot unavailable')
    return { ...this.lastGood, refreshing: this.refreshing }
  }

  async #namesFor(gameDir, config = {}) {
    const key = `${gameDir ?? ''}\u0000${config?.userDir ?? process.env.EU4_USER_DIR ?? ''}`
    if (!this.#namesCache.has(key)) {
      const promise = Promise.resolve().then(() => this.deps.loadCountryNames(gameDir, config))
      this.#namesCache.set(key, promise)
      promise.catch(() => {
        if (this.#namesCache.get(key) === promise) this.#namesCache.delete(key)
      })
    }
    return this.#namesCache.get(key)
  }

  #markStale(error) {
    this.lastError = error
    this.saveStaleError = error
    const message = errorMessage(error)
    if (this.lastGood) {
      this.lastGood = {
        ...this.lastGood,
        source: { ...this.lastGood.source, stale: true, refreshError: message },
      }
    }
    if (this.#loggedStale !== message) {
      this.#loggedStale = message
      this.errorLog(`save refresh failed (keeping last good snapshot): ${message}`)
    }
  }

  #logRuntime(available, error) {
    const state = available ? 'available' : 'unavailable'
    const detail = error ? String(error) : ''
    const key = `${state}\u0000${detail}`
    if (this.#loggedRuntimeKey === key) return
    this.#loggedRuntimeKey = key
    this.#loggedRuntimeAvailable = state
    if (!available) this.#loggedRuntimeWarnings = null
    this.runtimeLog(available ? 'runtime capture available' : `runtime capture unavailable${detail ? `: ${detail}` : ''} (save-only analysis)`)
  }

  async #pollCheck() {
    const config = this.getConfig() ?? {}
    let savePath
    let info
    try {
      savePath = await this.deps.resolveSavePath(config)
      info = await this.deps.stat(savePath)
    } catch (error) {
      // Save vanished / directory unreadable.  Never overwrite a good
      // snapshot; remember why it is stale and retry on the next tick.  While
      // queued work is still in flight leave stale/refreshError untouched (the
      // same rule as before), and keep any pending marker for the drain check.
      if (this.#stopped) return
      if (this.queueDepth === 0) {
        this.#pendingSave = false
        this.#markStale(error)
      }
      return
    }
    // Nothing new starts after stop(), even if the stat resolved after stop().
    if (this.#stopped) return
    const candidate = saveCandidate({ savePath, mtimeMs: info.mtimeMs, size: info.size })
    const unchanged = Boolean(this.lastGood) && Boolean(this.projection)
      && candidate.savePath === this.savePath && candidate.mtimeMs === this.mtimeMs && candidate.size === this.size
    if (unchanged) {
      // A queued refresh may have just committed exactly what this stat saw.
      // Drop the pending marker without decoding the same identity again.
      this.#pendingSave = false
      return
    }
    // Busy queue (long runtime capture / decode / force) or the initial read
    // still settling: remember one pending check.  The drain hook re-stats
    // after the current work finishes and only then decides whether to queue.
    if (this.queueDepth > 0 || (!this.lastGood && !this.initialSettled)) {
      this.#pendingSave = true
      return
    }
    // The same failed candidate is still in its retry cooldown: poll keeps
    // stat-ing every tick but must not queue another decode yet.
    if (this.#saveRetryCooling(candidate)) {
      this.#pendingSave = false
      return
    }
    this.#pendingSave = false
    this.#enqueue(() => this.#refreshSave()).catch((error) => { this.lastError = error })
  }

  /**
   * Full refresh: resolve save -> rakaly -> country names -> runtime capture
   * (when enabled and the game is running) -> analyze.  Keeps the previous
   * good snapshot and marks it stale on failure; throws only when there has
   * never been a good snapshot.
   */
  async #refreshSave(force = false) {
    const started = this.now()
    // Candidate identity for the failure backoff, filled in as far as this
    // attempt gets.  It is deliberately separate from the committed snapshot
    // (lastGood/savePath/mtimeMs/size) and never derived from lastGood.
    let failureCandidate = null
    try {
      const config = this.getConfig() ?? {}
      const savePath = await this.deps.resolveSavePath(config)
      failureCandidate = { savePath, mtimeMs: null, size: null }
      const before = await this.deps.stat(savePath)
      failureCandidate = { savePath, mtimeMs: before.mtimeMs, size: before.size }
      const gameDir = await this.deps.resolveGameDir(config)

      let decoded
      let names
      this.refreshing = true
      try {
        ;[decoded, names] = await Promise.all([
          this.deps.decodeSave(savePath),
          this.#namesFor(gameDir, config),
        ])
      } finally {
        this.refreshing = false
      }

      const after = await this.deps.stat(savePath)
      if (after.mtimeMs !== before.mtimeMs || after.size !== before.size) {
        // A save write was in flight.  The after-stat identity is what the
        // next poll will observe, so the failure belongs to that candidate.
        failureCandidate = { savePath, mtimeMs: after.mtimeMs, size: after.size }
        throw new Error('存档正在写入，请稍后重试')
      }

      const projection = projectSaveForRuntime(decoded)
      // Release the full decoded JSON as soon as the projection exists.
      decoded = null
      const decodeMs = this.now() - started

      const attempt = await this.#acquireRuntime(projection)
      this.#recordRuntimeOutcome(attempt.status)
      if (attempt.status !== 'disabled') this.lastRuntimeError = attempt.error

      const snapshot = this.#buildSnapshot(projection, names ?? {}, attempt.runtime, attempt.error)
      snapshot.source = {
        saveFile: path.basename(savePath),
        savePath,
        saveMtimeMs: after.mtimeMs,
        saveSize: after.size,
        refreshedAt: new Date(this.now()).toISOString(),
        decodeMs,
        stale: false,
      }

      this.projection = projection
      this.names = names ?? {}
      this.savePath = savePath
      this.mtimeMs = after.mtimeMs
      this.size = after.size
      this.decodeMs = decodeMs
      this.lastGood = snapshot
      this.lastError = null
      this.saveStaleError = null
      this.#loggedStale = null
      this.#saveFailure = null
      this.decodeCount += 1
      if (attempt.status !== 'disabled') this.#logRuntime(Boolean(attempt.runtime), attempt.error)
      this.log(`snapshot ready: date=${snapshot.game?.date ?? '?'} player=${snapshot.player?.tag ?? '?'} preferred=${snapshot.intention?.preferredCount ?? '?'} members=${snapshot.intention?.memberCount ?? '?'} runtime=${attempt.runtime ? 'available' : 'unavailable'} decodeMs=${decodeMs}`)
      return snapshot
    } catch (error) {
      this.refreshing = false
      this.#recordSaveFailure(failureCandidate, force)
      if (this.lastGood) {
        this.#markStale(error)
        return this.lastGood
      }
      this.lastError = error
      this.saveStaleError = error
      this.errorLog(`initial save load failed: ${errorMessage(error)}`)
      throw error
    }
  }

  /**
   * Runtime-only refresh: no rakaly decode, no country-name reload.  Uses the
   * retained projection + cached names + the latest runtime capture (or no
   * runtime at all when the game exited / bridge failed / game not running).
   */
  async #refreshRuntime() {
    if (!this.projection || !this.lastGood) return
    const wasAvailable = this.lastGood.runtime?.available === true
    const attempt = await this.#acquireRuntime(this.projection)
    this.#recordRuntimeOutcome(attempt.status)
    if (attempt.status !== 'disabled') this.lastRuntimeError = attempt.error
    if (attempt.status !== 'captured' && !wasAvailable) {
      // Save-only snapshot stays save-only; nothing visible changed.
      if (attempt.status === 'failed') this.#logRuntime(false, attempt.error)
      return
    }

    const snapshot = this.#buildSnapshot(this.projection, this.names ?? {}, attempt.runtime, attempt.error)
    const source = {
      saveFile: path.basename(this.savePath),
      savePath: this.savePath,
      saveMtimeMs: this.mtimeMs,
      saveSize: this.size,
      refreshedAt: new Date(this.now()).toISOString(),
      decodeMs: this.decodeMs,
      stale: Boolean(this.saveStaleError),
    }
    if (this.saveStaleError) source.refreshError = errorMessage(this.saveStaleError)
    snapshot.source = source
    this.lastGood = snapshot
    this.runtimeRefreshCount += 1
    this.#logRuntime(Boolean(attempt.runtime), attempt.error)
  }

  /**
   * Runtime capture shared by full and runtime-only refreshes.  Never throws:
   * a missing game, bridge error, timeout or non-JSON output all resolve to
   * `runtime: null` and the caller falls back to save-only analysis.
   */
  async #acquireRuntime(projection) {
    if (!this.runtimeEnabled) return { runtime: null, error: null, status: 'disabled' }

    let runtime
    if (this.runtimeFixture !== null) {
      // Development / test only: act as if captureRuntime returned the fixture.
      runtime = structuredClone(this.runtimeFixture)
    } else {
      let running = false
      try {
        running = await this.deps.isGameRunning()
      } catch {
        running = false
      }
      if (!running) return { runtime: null, error: null, status: 'not-running' }
      this.runtimeAttemptCount += 1
      try {
        const inputs = runtimeInputsFor(projection)
        runtime = await this.getRuntime({ decoded: projection, ...inputs })
      } catch (error) {
        return { runtime: null, error: errorMessage(error), status: 'failed' }
      }
    }

    if (!runtime || runtime.available !== true) {
      const reason = runtime && typeof runtime.error === 'string' ? runtime.error : 'runtime bridge unavailable'
      return { runtime: null, error: reason, status: 'failed' }
    }
    const warnings = Array.isArray(runtime.warnings)
      ? runtime.warnings.map((warning) => String(warning)).filter(Boolean)
      : []
    if (warnings.length > 0) {
      const warningKey = warnings.join('\u0000')
      if (this.#loggedRuntimeWarnings !== warningKey) {
        this.#loggedRuntimeWarnings = warningKey
        this.runtimeLog(`runtime bridge warnings: ${warnings.join(' | ')}`)
      }
    } else {
      this.#loggedRuntimeWarnings = null
    }
    this.runtimeCaptureCount += 1
    return { runtime, error: null, status: 'captured' }
  }

  #buildSnapshot(projection, names, runtime, runtimeError = null) {
    const snapshot = analyzeDecodedSave(projection, {
      names,
      ...(runtime ? { runtime } : {}),
    })
    snapshot.runtime = runtime
      ? publicRuntime(runtime)
      : { ...RUNTIME_UNAVAILABLE, ...(runtimeError ? { detail: String(runtimeError) } : {}) }
    // Presentation-only metadata for the overlay's four pages.  Computed from
    // the projection + names + runtime already in hand; no extra decoding and
    // no effect on the analysis fields above.
    snapshot.ui = buildUiMetadata(projection, names, runtime)
    return snapshot
  }
}
