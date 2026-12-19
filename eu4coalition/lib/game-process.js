/**
 * Cheap "is EU4 running?" probe so the service only starts Python when there
 * is a game to read.  Windows uses tasklist (no native dependency); on other
 * platforms the probe reports false and the service stays save-only.
 */

import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)

export async function isEu4Running() {
  if (process.platform !== 'win32') return false
  try {
    const { stdout } = await execFileAsync(
      'tasklist.exe',
      ['/FI', 'IMAGENAME eq eu4.exe', '/NH', '/FO', 'CSV'],
      { encoding: 'utf8', windowsHide: true, timeout: 5000, maxBuffer: 1024 * 1024 },
    )
    return /"eu4\.exe"/i.test(stdout)
  } catch {
    // tasklist missing / blocked: treat as "no game" instead of spawning the
    // bridge blindly.  The next runtime tick tries again.
    return false
  }
}
