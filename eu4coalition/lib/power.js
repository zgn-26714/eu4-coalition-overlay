/**
 * Runtime S(X) based G4 model and infantry/cavalry/artillery what-if.
 *
 * S is the Q15 CalcStrCur cache from EU4 (read-only runtime bridge).  The
 * arithmetic here mirrors the decompiled FUN_1403B0220 N/D formula. When the
 * runtime bridge supplies qualifiedSubjectsByOwner those exact per-subject
 * checks are used; older callers without it keep the explicitly labelled
 * permissive fallback.
 */

export const POWER_MODEL_VERSION = 'coalition-power-v1'
export const Q15 = 32768
const G4_PASS_Q = 24560
export const G4_PASS_OUT1 = 750

function asArray(value) {
  if (value === undefined || value === null) return []
  return Array.isArray(value) ? value : [value]
}

function cleanTag(value) {
  if (typeof value === 'string') {
    const tag = value.trim()
    return /^[A-Z0-9]{3}$/.test(tag) ? tag : null
  }
  if (value && typeof value === 'object') return cleanTag(value.country ?? value.tag ?? value.id ?? null)
  return null
}

function tags(value) {
  return [...new Set(asArray(value).map(cleanTag).filter(Boolean))]
}

export function truncDiv(a, b) {
  return Math.trunc(a / b)
}

/** out1 = floor((N<<15)/D * 1000/32768 + 0.5), computed as integers. */
export function out1FromQ15(q) {
  return Math.floor((q * 1000 * 2 + Q15) / (2 * Q15))
}

export function out1FromND(n, d) {
  if (!(d > 0) || !(n >= 0)) return null
  return out1FromQ15(Math.floor((n * Q15) / d))
}

function S(strength, tag) {
  if (!strength || !Object.prototype.hasOwnProperty.call(strength, tag)) return null
  const n = Number(strength[tag])
  return Number.isFinite(n) && n >= 0 ? Math.trunc(n) : null
}

/**
 * Compute FUN_1403B0220's N/D and out1 for one actor A targeting T.
 * Returns null when any required S value is absent.
 */
export function computePowerInputs(countries, actorTag, targetTag, strength, qualifiedByOwner = null) {
  const actor = countries?.[actorTag]
  const target = countries?.[targetTag]
  if (!actor || !target) return null
  const sA = S(strength, actorTag)
  const sT = S(strength, targetTag)
  if (sA === null || sT === null) return null
  let n = Q15 + sA
  let d = Q15 + sT
  const seen = new Set([actorTag, targetTag])
  let missing = null
  const add = (side, tag, coeff = 1) => {
    if (!tag || seen.has(tag)) return
    const value = S(strength, tag)
    if (value === null) { missing = tag; return }
    seen.add(tag)
    if (side === 'N') n += coeff === 1 ? value : Math.floor(value * coeff)
    else d += coeff === 1 ? value : Math.floor(value * coeff)
  }
  // When the runtime bridge supplied the verified per-subject qualification
  // list, use it.  Older/save-only callers without that map retain the
  // explicitly permissive fallback.
  const exactSubjects = qualifiedByOwner && typeof qualifiedByOwner === 'object'
  const qualified = (owner, tag) => {
    if (!exactSubjects) return true
    const list = qualifiedByOwner[owner]
    return Array.isArray(list) && list.includes(tag)
  }
  for (const tag of tags(target.subjects)) if (qualified(targetTag, tag)) add('D', tag)
  for (const tag of tags(actor.subjects)) if (qualified(actorTag, tag)) add('N', tag)
  for (const tag of tags(actor.current_at_war_with)) add('D', tag)
  for (const tag of tags(target.current_at_war_with)) add('N', tag)
  let out2 = 0
  for (const list of [target.preferred_coalition_against_us_array, target.coalition_against_us]) {
    for (const memberTag of tags(list)) {
      const member = countries[memberTag]
      if (!member || typeof member !== 'object') continue
      if (member.active_relations?.[targetTag]?.truce === true) continue
      if (seen.has(memberTag)) continue
      if (S(strength, memberTag) === null) { missing = memberTag; continue }
      seen.add(memberTag)
      n += S(strength, memberTag)
      out2 += 1
      for (const sub of tags(member.subjects)) add('N', sub)
    }
  }
  for (const ally of tags(target.allies)) {
    if (seen.has(ally)) continue
    const value = S(strength, ally)
    if (value === null) { missing = ally; continue }
    seen.add(ally)
    d += Math.floor(value / 2)
  }
  if (missing) return { missingS: missing }
  const q = Math.floor((n * Q15) / d)
  const out1 = out1FromQ15(q)
  return {
    actorTag, targetTag, n, d, q, out1, g4: out1 >= G4_PASS_OUT1, out2,
    subjectEligibility: exactSubjects
      ? 'runtime-qualified-direct-subjects'
      : 'permissive-all-serialized-direct-subjects',
  }
}

/** Smallest integer X such that out1FromND(N, D + X) < 750, or null. */
export function minimumAddedDToFail(n, d) {
  const current = out1FromND(n, d)
  if (current === null) return null
  if (current < G4_PASS_OUT1) return 0
  let hi = Math.max(1, d)
  while (out1FromND(n, d + hi) >= G4_PASS_OUT1) {
    hi *= 2
    if (hi > Number.MAX_SAFE_INTEGER / 4) return null
  }
  let lo = 0
  while (lo + 1 < hi) {
    const mid = Math.floor((lo + hi) / 2)
    if (out1FromND(n, d + mid) >= G4_PASS_OUT1) lo = mid
    else hi = mid
  }
  return hi
}

export function unitGain(runtime, kind) {
  const gains = runtime?.unitGains
  if (!gains || typeof gains !== 'object') return null
  const entry = gains[kind]
  const value = typeof entry === 'number' ? entry : entry?.q15Gain
  return Number.isFinite(value) && value >= 0 ? Math.trunc(value) : null
}

/**
 * Build the power block for every foreign targeter (or any actor list).
 * `runtime`: {available:boolean, cacheByTag:object, calcByTag?:object, unitGains?:object}
 */
export function buildPowerModel(save, runtime, actorTags) {
  if (!runtime?.available || !runtime.cacheByTag) return null
  const playerTag = cleanTag(save.player)
  if (!playerTag) return null
  const actors = {}
  for (const actorTag of actorTags) {
    const r = computePowerInputs(
      save.countries, actorTag, playerTag, runtime.cacheByTag,
      runtime.qualifiedSubjectsByOwner ?? null,
    )
    if (!r || r.missingS) {
      actors[actorTag] = { unknown: true, missingS: r?.missingS ?? null }
      continue
    }
    actors[actorTag] = {
      ...r,
      minimumAddedSToFail: minimumAddedDToFail(r.n, r.d),
    }
  }
  const targetCalcs = runtime.calcByTag ?? {}
  const targetCache = S(runtime.cacheByTag, playerTag)
  // The runtime bridge publishes per-regiment gains even when its total-S
  // cross-check is momentarily out of step with the game cache, marking the
  // block `verified: false`.  Keep that flag next to the copied block so the
  // overlay can tell verified, unverified and unavailable gains apart
  // (`null` = legacy/unknown, never treated as verified).
  const rawGains = runtime.unitGains && typeof runtime.unitGains === 'object' ? runtime.unitGains : null
  const unitGainsVerified = rawGains && typeof rawGains.verified === 'boolean' ? rawGains.verified : null
  return {
    modelVersion: POWER_MODEL_VERSION,
    targetTag: playerTag,
    target: {
      tag: playerTag,
      cacheS: targetCache,
      calcS: Number.isFinite(Number(targetCalcs[playerTag])) ? Math.trunc(Number(targetCalcs[playerTag])) : null,
    },
    cacheByTag: runtime.cacheByTag,
    calcByTag: targetCalcs,
    unitGains: rawGains,
    unitGainsVerified,
    qualifiedSubjectsByOwner: runtime.qualifiedSubjectsByOwner ?? null,
    subjectEligibility: runtime.qualifiedSubjectsByOwner
      ? 'runtime-qualified-direct-subjects'
      : 'permissive-all-serialized-direct-subjects',
    actors,
    caveats: [
      runtime.qualifiedSubjectsByOwner
        ? 'G4 uses runtime cache S and runtime-verified direct-subject qualification for N/D.'
        : 'G4 uses runtime cache S and permissive direct-subject qualification (qualification map unavailable).',
      'unit gains are full-strength same-type marginal contributions while paused; cavalry must respect per-army allowed ratio in the game.',
      'what-if predicts only the G4 arithmetic gate, not actual coalition membership or RNG.',
    ],
  }
}

/** Evaluate user-entered full-strength regiments. */
export function evaluateTroopWhatIf(power, units = {}) {
  if (!power?.available) return null
  const counts = {
    infantry: Math.max(0, Math.trunc(Number(units.infantry) || 0)),
    cavalry: Math.max(0, Math.trunc(Number(units.cavalry) || 0)),
    artillery: Math.max(0, Math.trunc(Number(units.artillery) || 0)),
  }
  const gains = {
    infantry: unitGain(power, 'infantry'),
    cavalry: unitGain(power, 'cavalry'),
    artillery: unitGain(power, 'artillery'),
  }
  const deltaS = (gains.infantry ?? 0) * counts.infantry + (gains.cavalry ?? 0) * counts.cavalry + (gains.artillery ?? 0) * counts.artillery
  const actors = {}
  for (const [tag, actor] of Object.entries(power.actors ?? {})) {
    if (!actor || actor.unknown) continue
    const afterOut1 = out1FromND(actor.n, actor.d + deltaS)
    const minimum = actor.minimumAddedSToFail
    actors[tag] = {
      tag,
      beforeOut1: actor.out1,
      beforeG4: actor.g4,
      afterOut1,
      afterG4: afterOut1 === null ? null : afterOut1 >= G4_PASS_OUT1,
      blocksG4: actor.g4 === true && afterOut1 !== null && afterOut1 < G4_PASS_OUT1,
      minUnits: {
        infantry: gains.infantry > 0 && minimum !== null ? Math.ceil(minimum / gains.infantry) : null,
        cavalry: gains.cavalry > 0 && minimum !== null ? Math.ceil(minimum / gains.cavalry) : null,
        artillery: gains.artillery > 0 && minimum !== null ? Math.ceil(minimum / gains.artillery) : null,
      },
    }
  }
  return { counts, gains, deltaS, actors }
}
