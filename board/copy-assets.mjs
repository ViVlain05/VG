// tldraw's fonts / icons / translations served by VG itself (works offline): node_modules/@tldraw/assets -> static/board/assets
import { cpSync, mkdirSync, rmSync } from "node:fs"
const src = new URL("./node_modules/@tldraw/assets/", import.meta.url)
const dst = new URL("../app/static/board/assets/", import.meta.url)
rmSync(dst, { recursive: true, force: true })
mkdirSync(dst, { recursive: true })
for (const d of ["fonts", "icons", "embed-icons"]) cpSync(new URL(d, src), new URL(d, dst), { recursive: true })
mkdirSync(new URL("translations", dst), { recursive: true })
for (const f of ["ru.json", "en.json", "languages.json", "main.json"]) {
  try { cpSync(new URL("translations/" + f, src), new URL("translations/" + f, dst)) } catch {}
}
console.log("assets copied")
