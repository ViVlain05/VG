export async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  })
  return r.json()
}

export async function upload(boardId, files) {
  const fd = new FormData()
  for (const f of files) fd.append("f", f, f.name || "file")
  const r = await fetch(`/api/board/${boardId}/upload`, { method: "POST", body: fd })
  return r.json()
}

export const toast = (t) => (window.VG?.toast ? window.VG.toast(t) : console.log(t))
