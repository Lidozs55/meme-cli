/** 语义版本与 SQLite schema 版本（旧库只做最小加列迁移，异构库一律拒收）。 */
export const VERSION = '0.16.0'
export const SCHEMA_VERSION = 3
/** 派生读音缓存引擎标识（跨语言挂载同一 .db 时校验）。 */
export const PHONETIC_ENGINE = 'ts:pinyin-pro'
