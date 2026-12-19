/**
 * Static TUR (ottoman) military-technology model inputs, extracted from the
 * installed EU4 1.37.5 common/technologies/mil.txt and common/units/*.txt.
 * Generated from research/coalition_ai/miltech/forecast_reference.json.
 * These are data, not a claim that every country follows the same unit list.
 */
export const MILTECH_MODEL_VERSION = 'tur-miltech-calibrated-v1'

/** Columns: mil, land_morale, military_tactics, infantry_fire, infantry_shock, cavalry_fire, cavalry_shock, artillery_fire, artillery_shock. */
export const TUR_MILTECH_TABLE = Object.freeze([
  Object.freeze([0, 2.0, 0.0, 0.25, 0.2, 0.0, 0.8, 0.0, 0.0]),
  Object.freeze([1, 2.0, 0.0, 0.35, 0.3, 0.0, 0.8, 0.0, 0.0]),
  Object.freeze([2, 2.0, 0.0, 0.35, 0.5, 0.0, 1.0, 0.0, 0.0]),
  Object.freeze([3, 2.5, 0.0, 0.35, 0.5, 0.0, 1.0, 0.0, 0.0]),
  Object.freeze([4, 3.0, 0.25, 0.35, 0.5, 0.0, 1.0, 0.0, 0.0]),
  Object.freeze([5, 3.0, 0.25, 0.35, 0.65, 0.0, 1.2, 0.0, 0.0]),
  Object.freeze([6, 3.0, 0.5, 0.55, 0.95, 0.0, 1.2, 0.0, 0.0]),
  Object.freeze([7, 3.0, 0.75, 0.55, 0.95, 0.0, 1.2, 1.0, 0.05]),
  Object.freeze([8, 3.0, 0.75, 0.8, 0.95, 0.0, 2.0, 1.0, 0.05]),
  Object.freeze([9, 3.0, 1.0, 0.8, 0.95, 0.0, 2.0, 1.0, 0.05]),
  Object.freeze([10, 3.0, 1.0, 0.8, 0.95, 0.0, 2.0, 1.0, 0.05]),
  Object.freeze([11, 3.0, 1.0, 0.8, 1.15, 0.5, 2.0, 1.0, 0.05]),
  Object.freeze([12, 3.0, 1.25, 0.8, 1.15, 0.5, 2.0, 1.0, 0.05]),
  Object.freeze([13, 3.0, 1.25, 0.8, 1.15, 0.5, 2.0, 1.4, 0.15]),
  Object.freeze([14, 3.0, 1.25, 1.1, 1.15, 0.5, 2.0, 1.4, 0.15]),
  Object.freeze([15, 4.0, 1.5, 1.1, 1.15, 0.5, 2.0, 1.4, 0.15]),
  Object.freeze([16, 4.0, 1.5, 1.1, 1.15, 0.5, 2.0, 2.4, 0.25]),
  Object.freeze([17, 4.0, 1.5, 1.1, 1.15, 0.5, 3.0, 2.4, 0.25]),
  Object.freeze([18, 4.0, 1.5, 1.1, 1.15, 0.5, 3.0, 2.4, 0.25]),
  Object.freeze([19, 4.0, 1.75, 1.1, 1.15, 0.5, 3.0, 2.4, 0.25]),
  Object.freeze([20, 4.0, 1.75, 1.6, 1.15, 0.5, 3.0, 2.4, 0.25]),
  Object.freeze([21, 4.0, 2.0, 1.6, 1.65, 0.5, 3.0, 2.4, 0.25]),
  Object.freeze([22, 4.0, 2.0, 1.6, 1.65, 1.0, 3.0, 4.4, 0.35]),
  Object.freeze([23, 4.0, 2.25, 1.6, 1.65, 1.0, 4.0, 4.4, 0.35]),
  Object.freeze([24, 4.0, 2.5, 1.6, 1.65, 1.0, 4.0, 4.4, 0.35]),
  Object.freeze([25, 4.0, 2.5, 1.6, 1.65, 1.0, 4.0, 6.4, 0.45]),
  Object.freeze([26, 5.0, 2.5, 1.6, 1.65, 1.0, 4.0, 6.4, 0.45]),
  Object.freeze([27, 5.0, 2.5, 2.1, 1.65, 1.0, 4.0, 6.4, 0.45]),
  Object.freeze([28, 5.0, 2.5, 2.1, 2.15, 1.0, 4.0, 6.4, 0.45]),
  Object.freeze([29, 5.0, 2.5, 2.1, 2.15, 1.0, 4.0, 6.4, 0.45]),
  Object.freeze([30, 6.0, 2.75, 2.1, 2.15, 1.0, 4.0, 6.4, 0.45]),
  Object.freeze([31, 6.0, 2.75, 3.1, 2.15, 1.0, 5.0, 6.4, 0.45]),
  Object.freeze([32, 6.0, 3.0, 3.1, 2.15, 1.0, 5.0, 8.4, 0.55]),
])

/** Ottoman/generic land unit templates with unlock tech and pips [OM, DM, OF, DF, OS, DS]. */
export const TUR_UNIT_CANDIDATES = Object.freeze({"infantry":[{"name":"eastern_carabinier","unlockTech":26,"pips":[3,3,4,3,3,3]},{"name":"ottoman_azab","unlockTech":5,"pips":[1,1,0,0,1,1]},{"name":"ottoman_janissary","unlockTech":9,"pips":[1,2,1,0,1,1]},{"name":"ottoman_new_model","unlockTech":30,"pips":[4,4,3,3,3,3]},{"name":"ottoman_nizami_cedid","unlockTech":23,"pips":[3,3,2,3,2,2]},{"name":"ottoman_reformed_janissary","unlockTech":19,"pips":[3,2,3,2,2,2]},{"name":"ottoman_sekban","unlockTech":12,"pips":[2,3,2,2,2,1]},{"name":"ottoman_yaya","unlockTech":1,"pips":[1,1,0,0,1,0]}],"cavalry":[{"name":"eastern_skirmisher","unlockTech":26,"pips":[4,3,1,2,4,3]},{"name":"eastern_uhlan","unlockTech":26,"pips":[4,3,2,1,3,4]},{"name":"ottoman_lancer","unlockTech":28,"pips":[5,3,1,1,5,3]},{"name":"ottoman_musellem","unlockTech":1,"pips":[1,1,0,0,2,1]},{"name":"ottoman_reformed_spahi","unlockTech":18,"pips":[3,3,1,1,3,3]},{"name":"ottoman_spahi","unlockTech":10,"pips":[3,2,0,0,3,2]},{"name":"ottoman_timariot","unlockTech":6,"pips":[2,1,0,0,2,1]},{"name":"ottoman_toprakli_dragoon","unlockTech":28,"pips":[4,4,2,2,3,3]},{"name":"ottoman_toprakli_hit_and_run","unlockTech":23,"pips":[4,3,2,0,4,3]}],"artillery":[{"name":"chambered_cannon","unlockTech":18,"pips":[1,1,3,2,1,2]},{"name":"chambered_demi_cannon","unlockTech":16,"pips":[2,1,2,2,0,1]},{"name":"coehorn_mortar","unlockTech":22,"pips":[2,3,2,4,1,2]},{"name":"culverin","unlockTech":10,"pips":[0,0,2,1,0,1]},{"name":"demi_culverin","unlockTech":16,"pips":[2,1,1,2,0,2]},{"name":"flying_battery","unlockTech":29,"pips":[4,3,5,4,2,2]},{"name":"grand_battery","unlockTech":29,"pips":[3,3,4,4,2,4]},{"name":"horse_artillery_unit","unlockTech":22,"pips":[4,2,3,3,1,1]},{"name":"houfnice","unlockTech":7,"pips":[0,1,1,0,0,0]},{"name":"howitzer","unlockTech":20,"pips":[2,2,3,2,1,2]},{"name":"large_cast_bronze_mortar","unlockTech":7,"pips":[2,0,0,0,0,0]},{"name":"large_cast_iron_bombard","unlockTech":13,"pips":[2,0,2,1,0,1]},{"name":"leather_cannon","unlockTech":18,"pips":[2,1,3,2,1,1]},{"name":"licorne","unlockTech":25,"pips":[3,3,3,4,1,2]},{"name":"pedrero","unlockTech":10,"pips":[1,0,1,0,0,2]},{"name":"royal_mortar","unlockTech":25,"pips":[5,2,4,3,1,1]},{"name":"small_cast_iron_bombard","unlockTech":13,"pips":[1,1,1,1,0,2]},{"name":"swivel_cannon","unlockTech":20,"pips":[3,1,3,2,1,2]}]}
)
