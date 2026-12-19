/**
 * Counterfactual TUR military-technology forecast for the G4 strength gate.
 *
 * This is a calibrated model, not an in-game mutation or an engine oracle:
 *   a(t): land_morale steps -> morale cache -> Taylor strength factor
 *   b(t): unit-template pips -> Q15 power -> cumulative tech weights/tactics
 *   S(t): sum per-regiment Q15 R with the live men/c/profile and frozen roster
 *
 * The model is intentionally explicit about its scope: Ottoman TUR, no new
 * recruitment/attrition, AI countries unchanged.  The caller must label it
 * as an estimate rather than a direct runtime measurement.
 */

import { G4_PASS_OUT1, out1FromND } from './power.js'
import {
  MILTECH_MODEL_VERSION,
  TUR_MILTECH_TABLE,
  TUR_UNIT_CANDIDATES,
} from './miltech-data.js'

export const FORECAST_VERSION = MILTECH_MODEL_VERSION
export const MAX_MILTECH = 32
const Q15 = 32768
const Q15_BASE = 34266
const K_CAL = 0.5505
const MORALE_X_FACTOR = 1482
const ARMS = Object.freeze({
  infantry: Object.freeze({ id: 0, fire: 3, shock: 4 }),
  cavalry: Object.freeze({ id: 1, fire: 5, shock: 6 }),
  artillery: Object.freeze({ id: 2, fire: 7, shock: 8 }),
})
const ID_TO_ARM = ['infantry', 'cavalry', 'artillery']

const powCache = new Map()

function powRec(base, exp) {
  if (exp === 0) return Q15
  if (exp <= 15) {
    let r = base
    for (let i = 1; i < exp; i++) r = Math.floor((r * base) / Q15)
    return r
  }
  const squared = Math.floor((base * base) / Q15)
  const value = powRec(squared, Math.floor(exp / 2))
  return (exp & 1) ? Math.floor((base * value) / Q15) : value
}

/** Replicates FUN_140aeddf0's integer exponentiation for the TUR table base. */
export function q15Power(exp) {
  if (!Number.isInteger(exp) || exp < 0) return null
  if (powCache.has(exp)) return powCache.get(exp)
  const squared = Math.floor((Q15_BASE * Q15_BASE) / Q15)
  let value
  if (exp <= 15) {
    value = Q15
    if (exp > 0) {
      value = Q15_BASE
      for (let i = 1; i < exp; i++) value = Math.floor((value * Q15_BASE) / Q15)
    }
  } else {
    value = powRec(squared, Math.floor(exp / 2))
    if (exp & 1) value = Math.floor((Q15_BASE * value) / Q15)
  }
  powCache.set(exp, value)
  return value
}

function powerMilli(exp) {
  return Math.floor((q15Power(exp) / Q15) * 1000 + 0.5)
}

function armOf(category) {
  if (typeof category === 'string') return Object.prototype.hasOwnProperty.call(ARMS, category) ? category : null
  return ID_TO_ARM[category] ?? null
}

/** Parent pips order: offensive morale, defensive morale, offensive fire, defensive fire, offensive shock, defensive shock. */
export function pipPowers(pips) {
  if (!Array.isArray(pips) || pips.length < 6 || pips.some((v) => !Number.isFinite(v))) return null
  const [om, dm, of, df, os, ds] = pips
  const eFire = 2 * (om + dm) + 3 * (of + df)
  const eShock = 2 * (om + dm) + 3 * (os + ds)
  return { x: powerMilli(eFire), y: powerMilli(eShock), eFire, eShock }
}

/** a = Taylor approximation of the AI strength morale factor; x is in 1/1000 morale. */
export function polyLandMorale(x) {
  const d = Math.trunc(x) - 4000
  return Math.max(0,
    6233 + Math.trunc((2057 * d) / 1000)
      + Math.trunc((82 * Math.trunc((d * d) / 1000)) / 1000))
}

/** Calibrated b for TUR's tech table and a unit template's pips. */
export function bAtTech(mil, profileOrPips, category) {
  const row = TUR_MILTECH_TABLE[mil]
  const armName = armOf(category)
  const pips = Array.isArray(profileOrPips) ? profileOrPips : profileOrPips?.pips
  if (!row || !armName || !pips) return null
  const power = pipPowers(pips)
  if (!power) return null
  const arm = ARMS[armName]
  const fireWeight = Math.round(row[arm.fire] * 1000)
  const shockWeight = Math.round(row[arm.shock] * 1000)
  const raw = Math.trunc((shockWeight * power.y) / 1000) + Math.trunc((fireWeight * power.x) / 1000)
  const tactics = row[2]
  const k = K_CAL * (1 + 2 * tactics)
  return Math.floor(raw * k + 0.5)
}

export function aAtTech(mil, actualATech = null, actualA = null) {
  const targetRow = TUR_MILTECH_TABLE[mil]
  if (!targetRow) return null
  const modeled = polyLandMorale(Math.round(MORALE_X_FACTOR * targetRow[1]))
  if (Number.isInteger(actualATech) && Number.isFinite(actualA) && actualA > 0 && TUR_MILTECH_TABLE[actualATech]) {
    const currentRow = TUR_MILTECH_TABLE[actualATech]
    const currentModel = polyLandMorale(Math.round(MORALE_X_FACTOR * currentRow[1]))
    // Anchor to a fresh live a (e.g. after a tick). A stale pre-tech cache is
    // very far from the modeled plateau; in that case use the model value
    // and tell the UI that the forecast assumes the cache refreshed.
    const ratio = actualA / currentModel
    if (ratio >= 0.88 && ratio <= 1.12) return Math.round(modeled * ratio)
  }
  return modeled
}

function q15R(b, c, men, a) {
  const r = Math.trunc((Math.trunc((b * c) / 1000) * Math.trunc((a * men) / 1000)) / 1000)
  return { r, q15: Math.trunc((r * Q15) / 1000) }
}

function sumS(regiments, profiles, bFor, a) {
  let s = 0
  const byArm = { infantry: 0, cavalry: 0, artillery: 0 }
  for (const reg of regiments) {
    const arm = ID_TO_ARM[reg.cat]
    const profile = profiles.get(`${reg.cat}:${reg.typeId}`)
    if (!arm || !profile) continue
    const b = bFor(arm, profile)
    const { q15 } = q15R(b, profile.c, reg.men, a)
    s += q15
    byArm[arm] += q15
  }
  return { s, byArm }
}

function bestUnlocked(mil, armName) {
  const arm = ARMS[armName]
  let best = null
  for (const candidate of TUR_UNIT_CANDIDATES[armName] ?? []) {
    if (candidate.unlockTech > mil) continue
    const b = bAtTech(mil, candidate.pips, arm.id)
    if (best === null || b > best.b || (b === best.b && candidate.name < best.name)) {
      best = { name: candidate.name, b, pips: candidate.pips }
    }
  }
  return best
}

/**
 * Build the forecast from the current power model and read-only runtime data.
 * `runtime.armyForecast` contains every regiment's men/type and each live
 * profile's parent pips/b/c.  No game state is written.
 */
export function buildMiltechForecast(power, runtime) {
  if (!power?.available) return null
  const targetTag = power.targetTag
  if (targetTag !== 'TUR') return { available: false, reason: 'unsupported-country', country: targetTag }
  const army = runtime?.armyForecast
  if (!army || !Array.isArray(army.regiments) || !Array.isArray(army.profiles) || !army.regiments.length) {
    return { available: false, reason: 'army-profile-unavailable' }
  }
  const currentMil = Number(runtime.playerMilTech ?? runtime.armyForecast?.playerMilTech)
  if (!Number.isInteger(currentMil) || currentMil < 0 || currentMil > MAX_MILTECH) {
    return { available: false, reason: 'player-miltech-unavailable' }
  }
  const anchorS = Number.isFinite(Number(power.target?.cacheS)) ? Math.trunc(Number(power.target.cacheS)) : Number(army?.calcS)
  if (!(anchorS > 0)) return { available: false, reason: 'target-S-unavailable' }

  const profiles = new Map(army.profiles.map((p) => [`${p.cat}:${p.typeId}`, p]))
  const regiments = army.regiments.filter((r) => profiles.has(`${r.cat}:${r.typeId}`))
  if (!regiments.length) return { available: false, reason: 'land-regiments-unavailable' }

  const actualA = Number(army.a)
  const modeledCurrentA = polyLandMorale(Math.round(MORALE_X_FACTOR * TUR_MILTECH_TABLE[currentMil][1]))
  const aAnchored = Number.isFinite(actualA) && actualA > 0
    && actualA / modeledCurrentA >= 0.88 && actualA / modeledCurrentA <= 1.12

  // Representative live profile per arm for concise b columns.
  const reps = {}
  for (const armName of ID_TO_ARM) {
    const arm = ARMS[armName]
    const list = army.profiles.filter((p) => p.cat === arm.id).sort((a, b) => a.typeId - b.typeId)
    if (list.length) reps[armName] = list[0]
  }

  // Direct-only b(t): relative tech evolution of the live parent, anchored to
  // the actual live b at the current tech. A zero b cannot be rescaled, so
  // artillery at mil4..6 uses the calibrated absolute model (0 -> 1727+).
  const directBFor = (mil, armName, profile) => {
    const actualB = Number(profile.b)
    const modelNow = bAtTech(currentMil, profile, ARMS[armName].id)
    const modelThen = bAtTech(mil, profile, ARMS[armName].id)
    if (Number.isFinite(actualB) && actualB > 0 && modelNow > 0 && modelThen !== null) {
      return Math.max(0, Math.round(modelThen * actualB / modelNow))
    }
    return modelThen
  }

  const predictedNow = sumS(regiments, profiles, (arm, p) => directBFor(currentMil, arm, p), aAtTech(currentMil, aAnchored ? currentMil : null, aAnchored ? actualA : null)).s
  // Anchor the whole curve to the S actually used by the current G4 rows.
  // This also absorbs tiny integer differences of the calibrated model.
  const offsetS = anchorS - predictedNow

  const rows = []
  for (let mil = currentMil; mil <= MAX_MILTECH; mil++) {
    const a = aAtTech(mil, aAnchored ? currentMil : null, aAnchored ? actualA : null)
    const direct = sumS(regiments, profiles, (arm, p) => directBFor(mil, arm, p), a)
    const chosen = {}
    let switchedAny = false
    for (const armName of ID_TO_ARM) {
      const rep = reps[armName]
      if (!rep) continue
      const currentModel = bAtTech(mil, rep, ARMS[armName].id)
      const best = bestUnlocked(mil, armName)
      const switched = Boolean(best && currentModel !== null && best.b > currentModel)
      chosen[armName] = switched ? best : null
      if (switched) switchedAny = true
    }
    const swapped = switchedAny
      ? sumS(regiments, profiles, (arm, p) => {
          const best = chosen[arm]
          return best ? best.b : directBFor(mil, arm, p)
        }, a)
      : direct

    const bDirect = {}
    const bSwap = {}
    const templates = {}
    for (const armName of ID_TO_ARM) {
      const rep = reps[armName]
      bDirect[armName] = rep ? directBFor(mil, armName, rep) : null
      const best = chosen[armName]
      bSwap[armName] = best ? best.b : bDirect[armName]
      templates[armName] = best ? best.name : null
    }
    const sDirect = direct.s + offsetS
    const sSwap = swapped.s + offsetS
    rows.push({
      mil,
      a,
      bDirect,
      bSwap,
      templates,
      sDirect,
      sSwap,
      deltaSDirect: sDirect - anchorS,
      deltaSSwap: sSwap - anchorS,
      switchGainS: sSwap - sDirect,
      byArmDirect: direct.byArm,
      byArmSwap: swapped.byArm,
      actors: {},
    })
  }

  const knownActors = Object.entries(power.actors ?? {})
    .filter(([, actor]) => actor && !actor.unknown && Number.isFinite(actor.n) && Number.isFinite(actor.d))
  for (const row of rows) {
    for (const [tag, actor] of knownActors) {
      const directD = actor.d - anchorS + row.sDirect
      const swapD = actor.d - anchorS + row.sSwap
      const directOut1 = out1FromND(actor.n, directD)
      const swapOut1 = out1FromND(actor.n, swapD)
      row.actors[tag] = {
        directOut1, directG4: directOut1 === null ? null : directOut1 >= G4_PASS_OUT1,
        swapOut1, swapG4: swapOut1 === null ? null : swapOut1 >= G4_PASS_OUT1,
      }
    }
  }

  const firstBlock = (tag, mode) => {
    const row = rows.find((r) => r.mil > currentMil && r.actors[tag]?.[`${mode}G4`] === false)
    if (!row) return null
    return {
      firstFailTech: row.mil,
      levelsNeeded: row.mil - currentMil,
      atFailOut1: row.actors[tag][`${mode}Out1`],
      atLastPassOut1: rows.find((r) => r.mil === row.mil - 1)?.actors[tag]?.[`${mode}Out1`] ?? null,
    }
  }
  const passing = knownActors.filter(([, actor]) => actor.g4 === true)
  const summaryActors = passing.map(([tag, actor]) => ({
    tag,
    beforeOut1: actor.out1,
    direct: firstBlock(tag, 'direct'),
    swap: firstBlock(tag, 'swap'),
  }))

  return {
    available: true,
    modelVersion: FORECAST_VERSION,
    kind: 'calibrated-estimate',
    scope: 'TUR military technology only; AI technology, armies, alliances, subjects and date held fixed',
    targetTag,
    currentMilTech: currentMil,
    maxMilTech: MAX_MILTECH,
    current: {
      a: actualA,
      bDirect: rows[0]?.bDirect ?? null,
      anchorS,
      calcS: Number.isFinite(Number(runtime?.calcByTag?.[targetTag] ?? army.calcS))
        ? Math.trunc(Number(runtime?.calcByTag?.[targetTag] ?? army.calcS)) : null,
      regimentCount: regiments.length,
      aAnchored,
    },
    summary: {
      currentlyPassingTags: passing.map(([tag]) => tag),
      actors: summaryActors,
    },
    rows,
    caveats: [
      '校准估算，不是游戏内实测或引擎原始返回值；仅适用于 TUR/ottoman 军科表与本局编成。',
      '模型假设：只升玩家军事科技；AI 科技/军队/联盟/属国与日期不变；无新增征募、伤亡、补员、事件或理念变化。',
      'a(t) 假定士气缓存已在 tick/自然时间刷新；未刷新时游戏里的 S_cache/a 暂不会变。',
      'b(t) 为基于 parent pips 与累计 fire/shock/tactics 的校准值；若实际理念/事件/顾问使修正偏离校准基线，绝对值会有误差。',
      '逐级 S 模型基线误差约0.002%，b 干净测点最大误差约0.14%，不是精确到个位的引擎输出。',
      '换装情景=每类换到该军科已解锁且 b 最高的模板，保留每团 men/c/profile；不代表综合最优、实际会换装或已发生。',
      'G4 只是军力门槛的算术通过/失败；不预测AI实际加入、退出、冷却或概率，也不保证已入网成员退出。',
    ],
  }
}
