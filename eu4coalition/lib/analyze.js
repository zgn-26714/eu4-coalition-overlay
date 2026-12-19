/**
 * Pure analysis of a decoded EU4 save.
 *
 * The intention reading comes from fields the game serializes per country:
 * preferred_coalition_target, preferred_coalition_score, coalition_target,
 * coalition_against_us and coalition_friends.
 *
 * This module evaluates the gates that the 1.37.5 "start coalition" action
 * score (FUN_14058aa00) checks before it can return its 1,000,000 weight:
 *
 *   G1  A.preferred_coalition_target == T
 *   G2  A.coalition_target == T  OR  A is not at war
 *   G3  AE modifier of A towards T <= -25 (in thousandths raw <= -25000)
 *   G4  out1 (relative strength in thousandths) >= 750  -> ALWAYS UNKNOWN
 *   G5  out2 (new eligible members beyond A and T) >= 3
 *
 * G1/G2/G3 are readable from the save. G5 is exact for the inspected save;
 * on general saves, if subject eligibility could change a sub-3 count, g5 is
 * null (unknown) rather than a definite failure.
 * G4 depends on CalcStrCur S(X), a runtime strength cache that is not
 * serialized, so it is never replaced by a land-power proxy here.  A targeter
 * that passes every known gate is therefore 'power_unknown' /
 * 'indeterminate', never 'pass'.
 *
 * The blocker shares are AI-count shares of unjoined targeters attributed to
 * the first known failing gate (or to an unresolved gate).  They are not
 * probabilities and not continuous resistance weights.  No probability is
 * emitted by this module.
 *
 * See research/coalition_ai/gates/REPORT.md and
 * research/coalition_ai/fields/REPORT.md for the binary and save-field
 * evidence.
 */

import { buildAdvice } from './advice.js'
import { buildMiltechForecast } from './miltech.js'
import { buildPowerModel, POWER_MODEL_VERSION } from './power.js'

export const MODEL_VERSION = 'coalition-gate-v1'

const SHARE_IDS = ['war_or_target', 'ae', 'members', 'power_unknown']
const MIN_MEMBERS = 4
const MIN_NEW_MEMBERS = 3
const AE_ACTION_MAX_RAW = -25000

function asArray(value) {
  if (value === undefined || value === null) return []
  return Array.isArray(value) ? value : [value]
}

function finiteNumber(value, fallback = 0) {
  const n = Number(value)
  return Number.isFinite(n) ? n : fallback
}

function cleanTag(value) {
  if (typeof value === 'string') {
    const tag = value.trim()
    return /^[A-Z0-9]{3}$/.test(tag) ? tag : null
  }
  if (value && typeof value === 'object') {
    return cleanTag(value.country ?? value.tag ?? value.id ?? null)
  }
  return null
}

function tags(value) {
  return [...new Set(asArray(value).map(cleanTag).filter(Boolean))]
}

// Windows-1252 code points in the 0x80..0x9F range that do not map 1:1 to
// Unicode code points. Rakaly's decoded strings can contain characters such as
// U+2013 and U+203A when UTF-8 bytes were originally read as Windows-1252.
const CP1252_BYTES = new Map([
  [0x20AC, 0x80], [0x201A, 0x82], [0x0192, 0x83], [0x201E, 0x84],
  [0x2026, 0x85], [0x2020, 0x86], [0x2021, 0x87], [0x02C6, 0x88],
  [0x2030, 0x89], [0x0160, 0x8A], [0x2039, 0x8B], [0x0152, 0x8C],
  [0x017D, 0x8E], [0x2018, 0x91], [0x2019, 0x92], [0x201C, 0x93],
  [0x201D, 0x94], [0x2022, 0x95], [0x2013, 0x96], [0x2014, 0x97],
  [0x02DC, 0x98], [0x2122, 0x99], [0x0161, 0x9A], [0x203A, 0x9B],
  [0x0153, 0x9C], [0x017E, 0x9E], [0x0178, 0x9F],
])

/** Undo the common UTF-8-read-as-Windows-1252 corruption in savegame strings. */
export function repairMojibake(value) {
  if (typeof value !== 'string' || value.length === 0) return value ?? ''
  const bytes = []
  for (const ch of value) {
    const codePoint = ch.codePointAt(0)
    if (codePoint <= 255) bytes.push(codePoint)
    else if (CP1252_BYTES.has(codePoint)) bytes.push(CP1252_BYTES.get(codePoint))
    else return value
  }
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(bytes))
  } catch {
    return value
  }
}

function countryIsValid(countries, tag) {
  if (!tag || tag === '---') return false
  const country = countries[tag]
  return Boolean(country && typeof country === 'object')
}

/**
 * Land headcount proxy kept for display/tests only.
 *
 * It is deliberately NOT used for any gate verdict: G4 (out1) depends on the
 * engine's runtime CalcStrCur S(X), which is not serialized and is not the
 * same scale as a simple sum of regiment strength.
 */
export function landPower(country) {
  let power = 0
  for (const army of asArray(country?.army)) {
    if (!army || typeof army !== 'object') continue
    for (const regiment of asArray(army.regiment)) {
      if (!regiment || typeof regiment !== 'object') continue
      const strength = finiteNumber(regiment.strength, 1)
      power += Math.max(0, strength) * 1000
    }
  }
  return Math.round(power)
}

function militaryTech(country) {
  return finiteNumber(country?.technology?.mil_tech, 0)
}

function collectSubjects(countries, roots) {
  const found = new Set()
  const queue = [...roots]
  while (queue.length > 0) {
    const ownerTag = queue.shift()
    const owner = countries[ownerTag]
    for (const subjectTag of tags(owner?.subjects)) {
      if (subjectTag === ownerTag || found.has(subjectTag)) continue
      if (!countryIsValid(countries, subjectTag)) continue
      found.add(subjectTag)
      queue.push(subjectTag)
    }
  }
  return found
}

function round1(value) {
  return Math.round((value + Number.EPSILON) * 10) / 10
}

/**
 * Allocate one-decimal percentages in tenths so the displayed values sum to
 * exactly 100.0 (i.e. 1000 tenths).  Zero total yields all-zero shares.
 */
function allocateGateShares(counts) {
  const entries = SHARE_IDS.map((id) => ({ id, count: counts[id] ?? 0 }))
  const total = entries.reduce((sum, entry) => sum + entry.count, 0)
  if (!(total > 0)) {
    return SHARE_IDS.map((id) => ({ id, pct: 0 }))
  }
  const exact = entries.map((entry) => ({
    id: entry.id,
    scaled: (entry.count / total) * 1000,
  }))
  const tenths = exact.map((entry) => Math.floor(entry.scaled))
  const remaining = 1000 - tenths.reduce((sum, value) => sum + value, 0)
  const order = exact
    .map((entry, index) => ({ index, remainder: entry.scaled - tenths[index] }))
    .sort((a, b) => b.remainder - a.remainder || a.index - b.index)
  for (let i = 0; i < remaining; i += 1) tenths[order[i % order.length].index] += 1
  return exact.map((entry, index) => ({ id: entry.id, pct: tenths[index] / 10 }))
}

/**
 * G3 input: the first aggressive_expansion modifier in A's relation entry for
 * T, converted to the engine's thousandths-of-an-opinion-point integer.
 *
 * Direction matters: countries[A].active_relations[T] is A's opinion of T,
 * not T's opinion of A.  Returns null when the relation or modifier is
 * missing; the engine returns 0 in that case, which fails the <= -25 check.
 */
function aeRawFor(country, targetTag) {
  const relation = country?.active_relations?.[targetTag]
  if (!relation) return null
  const ae = asArray(relation.opinion).find(
    (item) => item && item.modifier === 'aggressive_expansion',
  )
  if (!ae) return null
  const value = Number(ae.current_opinion)
  if (!Number.isFinite(value)) return null
  return Math.round(value * 1000)
}

/**
 * G5 input: out2, the number of new eligible coalition members beyond A and T.
 *
 * This mirrors report section 6.2's simplified exact algorithm:
 *   - the dedup `seen` set starts as {A, T}, then receives A's and T's
 *     subjects, A's and T's current war enemies;
 *   - candidates come from T.preferred_coalition_against_us_array (the
 *     serialized +0x1928 list), then T.coalition_against_us (+0x1910);
 *   - candidates are skipped when invalid, when they have a truce with T
 *     (relation flag +0x45 bit 0), or when already in `seen`;
 *   - accepted candidates count once and their subjects are added to `seen`.
 *
 * Limitation for saves other than the inspected one: subject qualification is
 * treated permissively here (every existing subject is added to the subject
 * set, and every accepted member's existing subjects are added).  This makes
 * `count` a lower bound: the engine's stricter qualification can only accept
 * more candidates, never fewer.  Therefore count >= 3 is still a definite
 * pass, while a lower count becomes an unknown G5 if any valid candidate was
 * skipped only because it might be an unqualified subject.  On the inspected
 * TUR save no such candidate exists (TRE is independently excluded by truce),
 * so that snapshot's results stay exact.
 */
function out2Estimate(countries, actorTag, targetTag) {
  const actor = countries[actorTag]
  const target = countries[targetTag]
  // Definite exclusions that do not depend on subject qualification.
  const firmSeen = new Set([actorTag, targetTag])
  for (const enemyTag of asArray(actor?.current_at_war_with)) firmSeen.add(enemyTag)
  for (const enemyTag of asArray(target?.current_at_war_with)) firmSeen.add(enemyTag)

  // Subjects might or might not pass the engine's qualification checks.  They
  // are kept separate so a skip caused only by this uncertainty is not
  // reported as a definite failure.
  const subjectSeen = new Set()
  const addSubjects = (country) => {
    for (const subjectTag of asArray(country?.subjects)) {
      if (countries[subjectTag]) subjectSeen.add(subjectTag)
    }
  }

  addSubjects(actor)
  addSubjects(target)

  let count = 0
  let subjectQualificationMatters = false
  const lists = [
    asArray(target?.preferred_coalition_against_us_array),
    asArray(target?.coalition_against_us),
  ]
  for (const list of lists) {
    for (const memberTag of list) {
      const member = countries[memberTag]
      if (!member || typeof member !== 'object') continue
      if (member.active_relations?.[targetTag]?.truce === true) continue
      if (firmSeen.has(memberTag)) continue
      if (subjectSeen.has(memberTag)) {
        subjectQualificationMatters = true
        continue
      }
      firmSeen.add(memberTag)
      count += 1
      addSubjects(member)
    }
  }
  return { count, subjectQualificationMatters }
}

/**
 * Evaluate the coalition-action gates for one foreign AI `tag` targeting the
 * player `targetTag`.
 *
 * G1 is already guaranteed because targeters are selected by the positive
 * preferred_coalition_target field.
 *
 * `truce` records whether this AI currently has a truce with the player
 * (`active_relations[player].truce === true`).  It is informational only:
 * targeters are never filtered here so the overlay can switch between the
 * eligible default and the full potential-targeter list losslessly.
 *
 * G4 (out1 >= 750) is always unknown here.  `weightStatus` is 'zero' when a
 * known gate (G2, G3 or G5) has failed, otherwise 'indeterminate'.  For
 * unjoined targeters the blocker is the first failing gate in engine order
 * (G2, G3, G5); if none fail the remaining blocker is unknown G4, or G5 when
 * subject eligibility could change its result.
 */
function evaluateTargeterGate(countries, tag, targetTag, isMember, powerActor) {
  const country = countries[tag]
  // Truce with the player.  G2 itself does not test a truce, so the overlay
  // needs this explicit boolean to exclude truce countries from its default.
  const truce = country?.active_relations?.[targetTag]?.truce === true

  // G2: already has T as current coalition target, or is not currently at war.
  const g2 = country?.coalition_target === targetTag || country?.is_at_war !== true

  // G3: first matching AE modifier, rounded to thousandths <= -25000.
  const aeRaw = aeRawFor(country, targetTag)
  const g3 = aeRaw !== null && aeRaw <= AE_ACTION_MAX_RAW

  // G5: out2 >= 3.
  const out2Result = out2Estimate(countries, tag, targetTag)
  const out2 = out2Result.count
  const g5 = out2 >= MIN_NEW_MEMBERS
    ? true
    : (out2Result.subjectQualificationMatters ? null : false)

  let blocker = null
  let status
  let weightStatus

  if (isMember) {
    status = 'joined'
    weightStatus = (!g2 || !g3 || g5 === false) ? 'zero' : 'indeterminate'
  } else if (!g2) {
    blocker = 'war_or_target'
    status = 'blocked'
    weightStatus = 'zero'
  } else if (!g3) {
    blocker = 'ae'
    status = 'blocked'
    weightStatus = 'zero'
  } else if (g5 === false) {
    blocker = 'members'
    status = 'blocked'
    weightStatus = 'zero'
  } else if (g5 === null) {
    // The permissive subject set may have hidden a valid new member.  G5 is
    // unknown, so no definite failure/weight-zero verdict is emitted.
    blocker = 'power_unknown'
    status = 'power_unknown'
    weightStatus = 'indeterminate'
  } else {
    // Everything the save can decide has passed.  G4 (out1) is unknown, so
    // the action weight can only be 0 or 1,000,000 depending on runtime S(X).
    blocker = 'power_unknown'
    status = 'power_unknown'
    weightStatus = 'indeterminate'
  }

  const gate = { g2, g3, g5, aeRaw, out2, truce, blocker, weightStatus, status }
  if (powerActor && !powerActor.unknown) {
    gate.g4 = powerActor.g4
    gate.out1 = powerActor.out1
    gate.g4Model = POWER_MODEL_VERSION
    if (!isMember) {
      if (gate.status === 'power_unknown' && gate.blocker === 'power_unknown' && gate.g5 === true) {
        if (gate.g4) {
          gate.blocker = null
          gate.status = 'power_pass'
          gate.weightStatus = 'ready'
        } else {
          // Keep the legacy bucket id for wire compatibility; the Client
          // labels a known g4=false result as a failed strength gate.
          gate.blocker = 'power_unknown'
          gate.status = 'blocked'
          gate.weightStatus = 'zero'
        }
      }
    }
  }
  return gate
}

function displayName(tag, countries, names) {
  const named = names?.[tag] ?? names?.get?.(tag)
  if (named) return String(named)
  const domestic = countries[tag]?.displayed_name ?? countries[tag]?.name
  if (typeof domestic === 'string' && domestic.length > 0) return repairMojibake(domestic)
  return tag
}

/**
 * @param {object} save JSON output from `rakaly json`.
 * @param {{names?: Record<string,string>|Map<string,string>}} [options]
 */
export function analyzeDecodedSave(save, options = {}) {
  if (!save || typeof save !== 'object') throw new TypeError('decoded save is not an object')
  const countries = save.countries
  if (!countries || typeof countries !== 'object') throw new TypeError('decoded save has no countries object')
  const playerTag = cleanTag(save.player) ?? tags(save.players_countries).at(-1)
  if (!countryIsValid(countries, playerTag)) throw new Error('无法从存档确定当前游玩国家')
  const player = countries[playerTag]
  const names = options.names ?? {}

  const playerSubjects = collectSubjects(countries, [playerTag])

  const formalMembers = tags(player.coalition_against_us)
    .filter((tag) => tag !== playerTag && countryIsValid(countries, tag))
  const formalSet = new Set(formalMembers)
  const reverseCandidates = tags(player.preferred_coalition_against_us_array)
    .filter((tag) => tag !== playerTag && countryIsValid(countries, tag))
  const reverseSet = new Set(reverseCandidates)

  // Positive per-country evidence of an AI's chosen coalition target.  This
  // is the preference/targeters layer; the target-side reverse array is only
  // an approximation and may be stale (e.g. QAR/TRE on the inspected save).
  const preferredEntries = Object.entries(countries)
    .filter(([tag, country]) => (
      tag !== playerTag
      && countryIsValid(countries, tag)
      && country?.human !== true
      && !playerSubjects.has(tag)
      && cleanTag(country?.preferred_coalition_target) === playerTag
    ))
  const preferredTags = preferredEntries.map(([tag]) => tag)
  const preferredSet = new Set(preferredTags)
  const powerModel = options.runtime?.available
    ? buildPowerModel(save, options.runtime, preferredTags)
    : null
  const miltechForecast = powerModel
    ? buildMiltechForecast({ ...powerModel, available: true }, options.runtime)
    : null

  // A vassal can still carry a stale preferred target in the save; it is not
  // an independent foreign AI for this reading.
  const excludedSubjects = Object.entries(countries)
    .filter(([tag, country]) => (
      tag !== playerTag
      && playerSubjects.has(tag)
      && cleanTag(country?.preferred_coalition_target) === playerTag
    ))
    .map(([tag]) => tag)

  const targeters = preferredEntries
    .map(([tag, country]) => {
      const isMember = formalSet.has(tag)
      return {
        tag,
        name: displayName(tag, countries, names),
        score: round1(finiteNumber(country.preferred_coalition_score, 0)),
        landPower: landPower(country),
        milTech: militaryTech(country),
        development: round1(finiteNumber(country.raw_development, 0)),
        cities: finiteNumber(country.num_of_cities, 0),
        isMember,
        inReverseList: reverseSet.has(tag),
        coalitionFriends: tags(country.coalition_friends),
        gate: evaluateTargeterGate(countries, tag, playerTag, isMember, powerModel?.actors?.[tag]),
      }
    })
    .sort((a, b) => b.score - a.score || a.tag.localeCompare(b.tag))

  const memberCount = formalMembers.length
  const preferredCount = targeters.length
  const scores = preferredEntries
    .map(([, country]) => finiteNumber(country.preferred_coalition_score, 0))
  const topScore = scores.length > 0 ? Math.max(...scores) : 0

  let level = 'quiet'
  if (memberCount >= MIN_MEMBERS) level = 'formed'
  else if (memberCount > 0) level = 'forming'
  else if (preferredCount > 0) level = 'pressure'

  const members = formalMembers.map((tag) => ({
    tag,
    name: displayName(tag, countries, names),
    score: round1(finiteNumber(countries[tag]?.preferred_coalition_score, 0)),
    landPower: landPower(countries[tag]),
    milTech: militaryTech(countries[tag]),
  }))

  // ---------------------------------------------------------------------
  // Decision summary and probability.
  //
  // `decision` only reports observed formal members (membership is read
  // directly from the save), the four-member threshold, and how many
  // unjoined targeters remain unresolved because G4 cannot be computed.
  // It is NOT a probabilistic forecast.
  // ---------------------------------------------------------------------
  const decision = {
    state: memberCount >= MIN_MEMBERS ? 'formed' : (memberCount > 0 ? 'started' : 'not_started'),
    joinedCount: memberCount,
    threshold: MIN_MEMBERS,
    observed: memberCount > 0,
    unresolvedCount: targeters.filter(
      (targeter) => !targeter.isMember && targeter.gate.weightStatus === 'indeterminate',
    ).length,
  }

  const probability = {
    available: false,
    value: null,
    reason: 'rng-and-runtime-not-reconstructible',
  }

  // ---------------------------------------------------------------------
  // Blocker attribution: count unjoined targeter AIs by the first known
  // failing gate (G2 -> G3 -> G5); if all known gates pass, G4 is unknown.
  // Shares are integer AI counts allocated in tenths, not probabilities or
  // continuous resistance weights.  Joined AIs are not in the denominator.
  // ---------------------------------------------------------------------
  const blockerCounts = Object.fromEntries(SHARE_IDS.map((id) => [id, 0]))
  let totalUnjoined = 0
  for (const targeter of targeters) {
    if (targeter.isMember || targeter.gate.status === 'power_pass') continue
    totalUnjoined += 1
    if (targeter.gate.blocker) blockerCounts[targeter.gate.blocker] += 1
  }
  const blockerReason = preferredCount === 0
    ? 'no_targeters'
    : (totalUnjoined === 0 ? 'all_joined' : 'has_unjoined')

  const blockers = {
    kind: 'gate-attribution',
    modelVersion: MODEL_VERSION,
    applicable: totalUnjoined > 0,
    reason: blockerReason,
    totalUnjoined,
    unit: 'ai-count',
    denominator: 'unjoined_targeters',
    shares: allocateGateShares(blockerCounts),
  }

  const version = save.savegame_version && typeof save.savegame_version === 'object'
    ? ['first', 'second', 'third', 'forth'].map((key) => save.savegame_version[key]).filter((v) => v !== undefined).join('.')
    : null
  const rawDate = typeof save.date === 'string' ? save.date : null
  const gameDate = rawDate ? rawDate.replaceAll('.', '-') : null

  const warnings = powerModel
    ? [
        'G4 is evaluated against the live runtime S cache with runtime-verified direct-subject eligibility when available. Cavalry what-if must respect the per-army allowed ratio in the game.',
        'G4 is only the military gate: passing or failing it does not give the final probability that an AI joins a coalition.',
      ]
    : [
        'G4 (out1 >= 750) is always unknown in save-only analysis: CalcStrCur S(X) is a runtime cache that is not serialized; landPower is not used as a verdict.',
        'G5 (out2 >= 3) uses the simplified section 6.2 algorithm with permissive subject eligibility; on general saves where that uncertainty can change the count, g5 is null / blocker power_unknown (indeterminate), never a definite failure.',
      ]

  const notes = [
    'blockers shares are AI counts among unjoined targeters, attributed to the first failing known gate (G2 war_or_target, G3 ae, G5 members) or to an unresolved gate (power_unknown: G4 always, or G5 when subject eligibility could change it); they are not probabilities or continuous weights.',
    'decision.state reflects only observed formal members versus the four-member threshold; unresolvedCount counts unjoined targeters whose known gates pass but whose G4 out1 is unknown.',
    'probability is fixed unavailable: RNG rolls, cooldowns and AI action selection after the weight are runtime-only and not reconstructible from the save.',
  ]

  // Wiki-based opinion advice is an additive layer.  It does not alter any
  // gate verdict, decision, blocker share or probability above.
  const advice = buildAdvice({
    save,
    countries,
    playerTag,
    targeters,
    members,
  })
  const localisedPlayerName = names?.[playerTag] ?? names?.get?.(playerTag)

  return {
    ok: true,
    modelVersion: MODEL_VERSION,
    game: {
      date: gameDate,
      rawDate,
      version,
      isIronman: save.is_ironman === true,
    },
    player: {
      tag: playerTag,
      // Localisation names (Chinese mod, else English) win for every country,
      // including the player; the save's embedded displayed name followed by
      // the country's domestic name / tag remain the fallbacks when no
      // localisation map is supplied for this tag.
      name: localisedPlayerName
        ? String(localisedPlayerName)
        : (repairMojibake(save.displayed_country_name ?? '') || displayName(playerTag, countries, names)),
      milTech: militaryTech(player),
      // Save-side current-country grouping tokens.  `unit_type` is the unit
      // model group (e.g. TUR -> ottoman; FRA -> western; MNG -> chinese;
      // INC -> south_american); technology_group is the research group and
      // graphical_culture the 3D sprite-pack key.  They only drive the
      // overlay's page-2 unit-model portraits, never coalition math.
      unitType: typeof player.unit_type === 'string' ? player.unit_type : null,
      technologyGroup: typeof player.technology_group === 'string' ? player.technology_group : null,
      graphicalCulture: typeof player.graphical_culture === 'string' ? player.graphical_culture : null,
    },
    intention: {
      level,
      topScore: round1(topScore),
      preferredCount,
      memberCount,
      reverseCount: reverseCandidates.length,
      atWar: player.is_at_war === true,
      targeters,
      members,
      anomalies: {
        excludedPlayerSubjects: excludedSubjects,
        preferredNotInReverse: preferredTags.filter((tag) => !reverseSet.has(tag)),
        reverseNotPreferred: reverseCandidates.filter((tag) => !preferredSet.has(tag)),
      },
    },
    decision,
    probability,
    blockers,
    ...(powerModel ? { power: { ...powerModel, available: true, ...(miltechForecast ? { miltechForecast } : {}) } } : {}),
    warnings,
    notes,
    advice,
  }
}
