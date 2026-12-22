import { atom, DEFAULT_THEME } from "tldraw"

/* Board look: three canvases (white · grey · total black like VG itself), Miro-like paper stickers. */
export const THEMES = [
  { key: "light", label: "Светлая", scheme: "light", bg: "#f2f2f2", line: "0,0,0", a: 0.075 },
  { key: "dark", label: "Серая", scheme: "dark", bg: "#161618", line: "255,255,255", a: 0.07 },
  { key: "black", label: "Чёрная", scheme: "dark", bg: "#0a0a0a", line: "255,255,255", a: 0.055 },
]
const saved = localStorage.getItem("vg.board.theme") || (localStorage.getItem("vg.board.dark") === "1" ? "dark" : "light")
export const themeAtom = atom("vg-theme", THEMES.find(t => t.key === saved) || THEMES[0])

export function setTheme(editor, key) {
  const t = THEMES.find(x => x.key === key) || THEMES[0]
  localStorage.setItem("vg.board.theme", t.key)
  themeAtom.set(t)
  editor.user.updateUserPreferences({ colorScheme: t.scheme })
}

/* Sticker paper: soft pastels, the same on every theme (paper stays paper on a dark board) */
const NOTE_LIGHT = {
  yellow: "#fff6a3", orange: "#ffd29a", "light-green": "#d8f5a2", green: "#b2e8b0", "light-blue": "#c4e6ff",
  blue: "#a9c9ff", "light-violet": "#ead9ff", violet: "#cfb8f7", "light-red": "#ffd3da", red: "#ffadb0",
  grey: "#eceef1", white: "#ffffff",
}
export const NOTE_SWATCH = NOTE_LIGHT

export const BOARD_THEME = (() => {
  const t = typeof structuredClone === "function" ? structuredClone(DEFAULT_THEME) : JSON.parse(JSON.stringify(DEFAULT_THEME))
  for (const scheme of ["light", "dark"]) {
    for (const [k, v] of Object.entries(NOTE_LIGHT)) {
      const c = t.colors?.[scheme]?.[k]
      if (c && typeof c === "object") { c.noteFill = v; c.noteText = "#1d1d1f" }
    }
  }
  return t
})()
