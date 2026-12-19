/**
 * Counter-coalition diplomatic advice derived from each AI's current total
 * opinion of the player.
 *
 * This layer is deliberately separate from the binary-verified gate verdicts
 * in analyze.js.  The thresholds (>= 0 for nonmembers, > +50 for existing
 * Outraged members, the rival exception, truce behaviour) come from the EU4
 * Wiki Alliance §Coalition section (oldid 175238, last verified for 1.30) and
 * are NOT binary-verified for 1.37.5.  They are advisory only: advice never
 * changes decision, blockers, gate verdicts or probability.
 *
 * Opinion direction is strictly A -> T:
 *   countries[A].active_relations[T].cached_sum
 * `cached_sum` is the integer cache of total opinion modifiers.  If it is
 * missing or non-finite, fall back to summing Math.trunc(current_opinion)
 * over the opinion object(s); if that is unavailable too, opinion is null.
 *
 * Gaps are measured in opinion points (never ducats).  cached_sum truncates
 * each modifier toward zero, so it can understate the continuous sum by
 * roughly 1-3 points (e.g. FEO -17 vs -17.742); treat gaps as approximate.
 */

export const ADVICE_VERSION = 'coalition-opinion-advice-v1'

const OUTRAGED = 'attitude_outraged'
const RIVALRY = 'attitude_rivalry'
const FOUR_MEMBER_THRESHOLD = 4
const MEMBER_INTEGER_TARGET = 51

const GROUP_ORDER = {
  nonmember_no_truce: 0,
  nonmember_truce: 1,
  member_outraged: 2,
  member_rival: 3,
  nonmember_rival: 4,
  other_attitude: 5,
}

function asArray(value) {
  if (value === undefined || value === null) return []
  return Array.isArray(value) ? value : [value]
}

function relationOf(countries, tag, targetTag) {
  return countries[tag]?.active_relations?.[targetTag] ?? null
}

/**
 * Integer total opinion cache, with a verified fallback.
 *
 * Prefer a finite cached_sum.  Otherwise, if every opinion entry carries a
 * numeric current_opinion, sum Math.trunc(current_opinion); otherwise null.
 */
function currentOpinionOf(relation) {
  if (!relation) return null
  const cached = relation.cached_sum
  if (cached !== null && cached !== undefined && cached !== ''
    && Number.isFinite(Number(cached))) {
    return Number(cached)
  }
  const opinions = asArray(relation.opinion)
  if (opinions.length === 0) return null
  let sum = 0
  for (const entry of opinions) {
    const raw = entry?.current_opinion
    if (raw === null || raw === undefined || raw === '') return null
    const value = Number(raw)
    if (!Number.isFinite(value)) return null
    sum += Math.trunc(value)
  }
  return sum
}

function buildDraft(tag, name, isMember, countries, targetTag) {
  const relation = relationOf(countries, tag, targetTag)
  const attitude = typeof relation?.attitude === 'string' ? relation.attitude : null
  const truce = relation?.truce === true
  const currentOpinion = currentOpinionOf(relation)

  let group
  let thresholdOp = null
  let threshold = null
  let minimumIntegerTarget = null
  let opinionGap = null
  let urgency
  let actionKey

  if (attitude === RIVALRY) {
    // Rivals keep the rivalry attitude regardless of opinion.  Do NOT emit a
    // mechanical >+50 gap here (e.g. VEN would misleadingly become +160).
    group = isMember ? 'member_rival' : 'nonmember_rival'
    urgency = 'rival_no_opinion_lever'
    actionKey = 'peace_or_wait_AE'
  } else if (attitude === OUTRAGED) {
    if (isMember) {
      group = 'member_outraged'
      thresholdOp = '>'
      threshold = 50
      minimumIntegerTarget = MEMBER_INTEGER_TARGET
      opinionGap = currentOpinion === null
        ? null
        : Math.max(0, MEMBER_INTEGER_TARGET - currentOpinion)
      urgency = 'structural_or_long_term'
      actionKey = 'opinion_or_truce'
    } else {
      group = truce ? 'nonmember_truce' : 'nonmember_no_truce'
      thresholdOp = '>='
      threshold = 0
      minimumIntegerTarget = 0
      opinionGap = currentOpinion === null
        ? null
        : Math.max(0, 0 - currentOpinion)
      urgency = truce ? 'before_truce_expires' : 'now'
      actionKey = truce ? 'improve_before_truce_ends' : 'improve_opinion_until_not_outraged'
    }
  } else {
    // Neutral, friendly, allied, hostile, missing relation/attitude, etc.:
    // the Wiki outraged/rivalry thresholds simply do not apply.
    group = 'other_attitude'
    urgency = 'not_applicable'
    actionKey = 'none'
  }

  return {
    tag,
    name,
    isMember,
    priority: 0,
    group,
    attitude,
    currentOpinion,
    thresholdOp,
    threshold,
    minimumIntegerTarget,
    opinionGap,
    urgency,
    actionKey,
  }
}

function compareDrafts(a, b) {
  const rankDiff = GROUP_ORDER[a.group] - GROUP_ORDER[b.group]
  if (rankDiff !== 0) return rankDiff
  const aGap = typeof a.opinionGap === 'number' ? a.opinionGap : Number.POSITIVE_INFINITY
  const bGap = typeof b.opinionGap === 'number' ? b.opinionGap : Number.POSITIVE_INFINITY
  if (aGap !== bGap) return aGap - bGap
  return a.tag.localeCompare(b.tag)
}

function buildWarContext(save, countries, playerTag, formalMembers) {
  const player = countries[playerTag]
  const atWarWith = new Set(asArray(player?.current_at_war_with).filter((tag) => typeof tag === 'string'))
  const wars = asArray(save?.active_war).filter((war) => war && typeof war === 'object')
  const coalitionWar = wars.find((war) => (
    war.is_coalition === true
    && (asArray(war.attackers).includes(playerTag) || asArray(war.defenders).includes(playerTag))
  )) ?? null

  return {
    formalMemberCount: formalMembers.length,
    formalMembers: [...formalMembers],
    fourMemberThreshold: FOUR_MEMBER_THRESHOLD,
    playerAtWarWithMembers: formalMembers.some((tag) => atWarWith.has(tag)),
    currentCoalitionWar: coalitionWar !== null,
    warDefenders: coalitionWar ? asArray(coalitionWar.defenders).slice() : [],
    originalAttacker: coalitionWar?.original_attacker ?? null,
    originalDefender: coalitionWar?.original_defender ?? null,
    // The formal members of the coalition are a different set from every
    // defender in the war (allies of members also fight).  Kept explicit so
    // the UI cannot conflate the two.
    wikiTruceNote: 'Per the Wiki (1.30, not binary-verified for 1.37.5), an AI member leaves instantly if it has a truce with the coalition target, and a coalition dissolves after a coalition war, but AE remains and the coalition may reform after the truce expires.',
  }
}

const CAVEATS = [
  'Opinion thresholds come from the EU4 Wiki Alliance §Coalition section (oldid 175238, last verified for 1.30); they are NOT binary-verified for 1.37.5.',
  'This advice is Wiki-based guidance, not an engine probability, and it never changes the gate verdicts, decision, blockers or the unavailable probability.',
  'Gaps are in opinion points, not ducats; the save provides no ducat or time conversion for diplomatic actions.',
  'currentOpinion uses the cached_sum integer cache of the current save snapshot; it can change with monthly recalculation, AE decay and modifier expiry/addition.',
  'The integer cached_sum can understate the continuous opinion sum by roughly 1-3 points (for example FEO -17 vs -17.742); treat every gap as approximate ("about +N") and leave a small margin.',
  'Per the Wiki, a nonmember Outraged AI loses Outraged on the next monthly tick once total opinion is at least 0; it does not leave a coalition immediately because it is not a member yet.',
  'Per the Wiki, an existing Outraged member needs more than +50 total opinion to lose Outraged, and then leaves only after a few months (not instantly); a member with a truce would leave instantly.',
  'Rival attitude is an exception: improving opinion does not remove Rivalry, so rivals such as VEN get no opinion gap; truce/peace or long-term AE reduction are different levers.',
  'A truce is temporary: a nonmember with a truce cannot join while it lasts, so its gap is a "before the truce expires" task, not an immediate risk; do not guess truce end dates from this save.',
  'G4 (out1 >= 750) remains unknown because CalcStrCur S(X) is runtime-only and not serialized; do not treat this advice as proof that a targeter will start a coalition.',
]

/**
 * Build the top-level `advice` object attached to analyzeDecodedSave's result.
 *
 * @param {object} input
 * @param {object} input.save decoded save JSON (for active_war)
 * @param {object} input.countries save.countries
 * @param {string} input.playerTag target player tag T
 * @param {object[]} input.targeters analysis.intention.targeters
 * @param {object[]} input.members analysis.intention.members (formal members)
 */
export function buildAdvice({ save, countries, playerTag, targeters = [], members = [] } = {}) {
  const formalMembers = []
  const entries = new Map()

  for (const targeter of asArray(targeters)) {
    const tag = typeof targeter?.tag === 'string' ? targeter.tag : null
    if (!tag) continue
    if (!entries.has(tag)) {
      entries.set(tag, {
        tag,
        name: typeof targeter.name === 'string' && targeter.name ? targeter.name : tag,
        isMember: targeter.isMember === true,
      })
    } else if (targeter.isMember === true) {
      entries.get(tag).isMember = true
    }
  }

  for (const member of asArray(members)) {
    const tag = typeof member?.tag === 'string' ? member.tag : null
    if (!tag) continue
    if (!formalMembers.includes(tag)) formalMembers.push(tag)
    if (!entries.has(tag)) {
      entries.set(tag, {
        tag,
        name: typeof member.name === 'string' && member.name ? member.name : tag,
        isMember: true,
      })
    } else {
      entries.get(tag).isMember = true
    }
  }

  const drafts = [...entries.values()].map((entry) => buildDraft(
    entry.tag, entry.name, entry.isMember, countries, playerTag,
  ))
  drafts.sort(compareDrafts)
  const items = drafts.map((draft, index) => ({ ...draft, priority: index + 1 }))

  const rivalNotes = items
    .filter((item) => item.group === 'member_rival' || item.group === 'nonmember_rival')
    .map((item) => ({
      tag: item.tag,
      attitude: item.attitude,
      currentOpinion: item.currentOpinion,
      opinionGap: item.opinionGap,
      reason: 'rival-exception',
    }))

  const sumGaps = (predicate) => items.reduce(
    (sum, item) => sum + (predicate(item) && typeof item.opinionGap === 'number' ? item.opinionGap : 0),
    0,
  )
  const totals = {
    urgentNonMemberGap: sumGaps((item) => item.group === 'nonmember_no_truce'),
    allNonMemberGap: sumGaps((item) => !item.isMember),
    outragedMemberGap: sumGaps((item) => item.group === 'member_outraged'),
  }

  return {
    adviceVersion: ADVICE_VERSION,
    kind: 'wiki-based-opinion-advice',
    withinModel: 'not-engine-probability',
    thresholdSource: 'EU4 Wiki Alliance §Coalition oldid 175238 (last verified 1.30); not binary-verified for 1.37.5',
    opinionField: 'countries[A].active_relations[T].cached_sum',
    unit: 'opinion-points-not-ducats',
    items,
    rivalNotes,
    warContext: buildWarContext(save, countries, playerTag, formalMembers),
    caveats: [...CAVEATS],
    totals,
  }
}
