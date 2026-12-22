import { createRoot } from "react-dom/client"
import "tldraw/tldraw.css"
import "./board.css"
import { App } from "./App.jsx"

/* VG loads this module the first time SP opens: mount(el) -> {addPaths, onShow, onHide, openBoard, newBoard, current}. */
export function mount(el) {
  const bridge = { app: {}, board: {} }
  createRoot(el).render(<App bridge={bridge} />)
  return {
    addPaths: (p) => bridge.board.addPaths?.(p),
    onShow: () => bridge.board.onShow?.(),
    onHide: () => bridge.board.onHide?.(),
    openBoard: (id) => bridge.app.open?.(id),
    newBoard: () => bridge.app.newBoard?.(),
    current: () => bridge.app.current,
  }
}
