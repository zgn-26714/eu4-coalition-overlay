/**
 * Lightweight projection of a rakaly-decoded save, for runtime-only refreshes.
 *
 * A full decoded save is tens of megabytes (37 MB for the reference save).
 * The periodic runtime refresh only needs the handful of fields read by
 * analyze.js / advice.js / power.js / miltech.js.  This projection keeps
 * exactly those fields so the full JSON can be released after decoding.
 *
 * The projection is intentionally boring: every copied value keeps its
 * original shape (string / array / object) because the analysis tolerates
 * both single values and arrays.  Only fields that no analysis code reads
 * are dropped.  See test/projection.test.mjs for the equivalence test against
 * the real save.
 */

import { analyzeDecodedSave } from './analyze.js'

// Scalar / tag-list fields read on every country by analyze.js + power.js +
// advice.js.  `subjects`, `current_at_war_with`, `allies`, `coalition_friends`
// and the coalition preference lists keep their raw save representation.
const COUNTRY_FIELDS = [
  'preferred_coalition_target',
  'preferred_coalition_score',
  'coalition_target',
  'coalition_against_us',
  'preferred_coalition_against_us_array',
  'is_at_war',
  'current_at_war_with',
  'allies',
  'subjects',
  'human',
  'coalition_friends',
  'raw_development',
  'num_of_cities',
  'displayed_name',
  'name',
  // Current-country unit-model group (and its save-side companions), used by
  // the overlay's page-2 unit portraits; they are pure presentation metadata.
  'unit_type',
  'technology_group',
  'graphical_culture',
]

const RELATION_FIELDS = ['cached_sum', 'truce', 'attitude']
const OPINION_FIELDS = ['modifier', 'current_opinion']
const WAR_FIELDS = ['is_coalition', 'attackers', 'defenders', 'original_attacker', 'original_defender']
const SAVE_FIELDS = ['player', 'players_countries', 'date', 'savegame_version', 'is_ironman', 'displayed_country_name']
const PSEUDO_COUNTRY_TAGS = new Set(['---', 'REB', 'PIR', 'NAT'])

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function pick(source, fields) {
  const out = {}
  for (const key of fields) {
    if (Object.prototype.hasOwnProperty.call(source, key)) out[key] = source[key]
  }
  return out
}

// Same tag reader as analyze.js / power.js: a raw string, or an object with
// one of country/tag/id.
function cleanTag(value) {
  if (typeof value === 'string') {
    const tag = value.trim()
    return /^[A-Z0-9]{3}$/.test(tag) ? tag : null
  }
  if (value && typeof value === 'object') return cleanTag(value.country ?? value.tag ?? value.id ?? null)
  return null
}

function tagList(value) {
  const list = value === undefined || value === null ? [] : (Array.isArray(value) ? value : [value])
  return list.map(cleanTag).filter(Boolean)
}

function provinceDiscoveredBy(province, tag) {
  const by = province?.discovered_by
  if (Array.isArray(by)) return by.includes(tag)
  if (typeof by === 'string') return by === tag
  if (isObject(by)) return Object.prototype.hasOwnProperty.call(by, tag)
  return false
}

/**
 * Tags of countries the player can see in their own game view ("玩家视野").
 *
 * The save has no single `known_countries` list, so this is derived from the
 * same two sources the game shows on the player's map / diplomacy screen:
 *   - owners of any province whose `discovered_by` list contains the player
 *     (the province is no longer under Terra Incognita for the player), and
 *   - countries the player's country has a diplomatic relation entry with
 *     (`countries[player].active_relations`), plus direct ties such as
 *     allies/subjects/rivals/enemies/war opponents as a defensive union.
 * The player's own tag is always included.  Returns a sorted array of real
 * 3-character tags present as country objects in the save.
 *
 * Note: rakaly's `group` output stores province id N under key "-N" and
 * `owned_provinces` as positive ids; this routine iterates province objects
 * directly so it is independent of that key representation.
 */
export function playerVisionTags(decoded, playerTag) {
  if (!isObject(decoded) || !playerTag) return []
  const countries = isObject(decoded.countries) ? decoded.countries : {}
  const tags = new Set([playerTag])
  const add = (value) => {
    for (const tag of tagList(value)) tags.add(tag)
  }
  const player = countries[playerTag]
  if (isObject(player)) {
    if (isObject(player.active_relations)) {
      for (const tag of Object.keys(player.active_relations)) add(tag)
    }
    for (const field of ['allies', 'extended_allies', 'subjects', 'enemy', 'rival', 'current_at_war_with']) {
      if (player[field] !== undefined) add(player[field])
    }
  }
  const provinces = isObject(decoded.provinces) ? decoded.provinces : {}
  for (const province of Object.values(provinces)) {
    if (!isObject(province)) continue
    const owner = typeof province.owner === 'string' ? province.owner.trim() : null
    if (!owner || !/^[A-Z0-9]{3}$/.test(owner)) continue
    if (provinceDiscoveredBy(province, playerTag)) tags.add(owner)
  }
  return [...tags]
    .filter((tag) => /^[A-Z0-9]{3}$/.test(tag) && !PSEUDO_COUNTRY_TAGS.has(tag)
      && isObject(countries[tag]) && !Array.isArray(countries[tag]))
    .sort()
}

/**
 * Only the player relation is consulted: analyze.js reads AE modifiers of
 * A -> T, advice.js reads opinion / attitude / truce of A -> T and power.js
 * reads truce of A -> T.  No code reads a relation to any other country.
 */
function projectRelation(relation) {
  if (!isObject(relation)) return {}
  const out = pick(relation, RELATION_FIELDS)
  if (Object.prototype.hasOwnProperty.call(relation, 'opinion')) {
    const list = Array.isArray(relation.opinion) ? relation.opinion : [relation.opinion]
    out.opinion = list.map((entry) => (isObject(entry) ? pick(entry, OPINION_FIELDS) : {}))
  }
  return out
}

/**
 * landPower() only reads army[].regiment[].strength.  Armies of countries
 * that are neither targeters nor formal members are never measured, so they
 * are dropped entirely.
 */
function projectArmy(country) {
  if (!Object.prototype.hasOwnProperty.call(country, 'army')) return undefined
  const armies = Array.isArray(country.army) ? country.army : [country.army]
  const out = []
  for (const army of armies) {
    if (!isObject(army)) continue
    const rawRegiments = Array.isArray(army.regiment) ? army.regiment : (army.regiment === undefined || army.regiment === null ? [] : [army.regiment])
    const regiments = []
    for (const regiment of rawRegiments) {
      if (!isObject(regiment)) continue
      regiments.push(Object.prototype.hasOwnProperty.call(regiment, 'strength') ? { strength: regiment.strength } : {})
    }
    if (regiments.length > 0) out.push({ regiment: regiments })
  }
  return out
}

/**
 * @param {object} decoded full JSON returned by `rakaly json`.
 * @returns {{player:string, date?:string, savegame_version?:object, is_ironman?:boolean,
 *   displayed_country_name?:string, players_countries?:unknown, active_war?:object[],
 *   countries:Record<string, object>}}
 */
export function projectSaveForRuntime(decoded) {
  if (!decoded || typeof decoded !== 'object') throw new TypeError('decoded save is not an object')
  const countries = decoded.countries
  if (!countries || typeof countries !== 'object') throw new TypeError('decoded save has no countries object')

  // analyze.js: cleanTag(save.player) ?? tags(save.players_countries).at(-1)
  const playerTag = cleanTag(decoded.player) ?? tagList(decoded.players_countries).at(-1) ?? null
  const player = playerTag ? countries[playerTag] : null

  // The same predicates analyze.js uses to pick targeters and formal members;
  // those are exactly the countries whose landPower is part of the snapshot.
  const neededArmies = new Set()
  if (playerTag) {
    for (const tag of tagList(player?.coalition_against_us)) {
      if (tag !== playerTag && isObject(countries[tag])) neededArmies.add(tag)
    }
  }
  for (const [tag, country] of Object.entries(countries)) {
    if (tag !== playerTag && isObject(country) && country.human !== true
      && cleanTag(country.preferred_coalition_target) === playerTag) {
      neededArmies.add(tag)
    }
  }

  const projectedCountries = {}
  for (const [tag, country] of Object.entries(countries)) {
    // Non-object entries are never treated as valid countries by analyze.js.
    if (!isObject(country)) continue
    const out = pick(country, COUNTRY_FIELDS)
    if (isObject(country.technology) && Object.prototype.hasOwnProperty.call(country.technology, 'mil_tech')) {
      out.technology = { mil_tech: country.technology.mil_tech }
    }
    if (playerTag && isObject(country.active_relations)
      && Object.prototype.hasOwnProperty.call(country.active_relations, playerTag)) {
      out.active_relations = { [playerTag]: projectRelation(country.active_relations[playerTag]) }
    }
    if (neededArmies.has(tag)) {
      const army = projectArmy(country)
      if (army !== undefined) out.army = army
    }
    projectedCountries[tag] = out
  }

  const projected = pick(decoded, SAVE_FIELDS)
  projected.countries = projectedCountries
  // Presentation-only helper for ui.playerVisionStrengthTop; derived from the
  // raw save before provinces are dropped so runtime-only refreshes keep it.
  projected.playerVisionTags = playerVisionTags(decoded, playerTag)
  if (Array.isArray(decoded.active_war)) {
    projected.active_war = decoded.active_war
      .filter((war) => isObject(war))
      .map((war) => pick(war, WAR_FIELDS))
  }
  return projected
}

/**
 * Runtime bridge inputs derived from a projected save.  This is the same
 * actor/subject logic as CoalitionSaveService in save-source.js: targeters
 * are foreign countries preferring the player as coalition target (the
 * original code does not filter human/subject edge cases here; it passes the
 * raw actor list so runtime membership lists line up with analyze).
 */
export function runtimeInputsFor(save) {
  const playerTag = save?.player
  const countries = save?.countries ?? {}
  const actorTags = Object.entries(countries)
    .filter(([tag, country]) => tag !== playerTag && country?.preferred_coalition_target === playerTag)
    .map(([tag]) => tag)
  const subjectPairs = []
  for (const owner of [playerTag, ...actorTags]) {
    const raw = countries?.[owner]?.subjects
    const list = Array.isArray(raw) ? raw : (raw ? [raw] : [])
    for (const item of list) {
      const subject = typeof item === 'string' ? item : (item?.country ?? item?.tag ?? null)
      if (typeof subject === 'string' && /^[A-Z0-9]{3}$/.test(subject)) subjectPairs.push([owner, subject])
    }
  }
  const parsedMilTech = Number(countries?.[playerTag]?.technology?.mil_tech)
  const playerMilTech = Number.isInteger(parsedMilTech) ? parsedMilTech : null
  return { playerTag, actorTags, subjectPairs, playerMilTech }
}

/**
 * Internal check used by tests: analyzing the projection and the full decoded
 * save must give identical results.  Not used on the hot path.
 */
export function analyzeProjectionLikeFull(decoded, options = {}) {
  return analyzeDecodedSave(projectSaveForRuntime(decoded), options)
}
