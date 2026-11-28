import { useEffect, useState } from 'react'
import { api } from '../api'
import { Card } from './Card'

interface Recording { name: string; bytes: number; seconds: number; created: number }

const url = (name: string) => `/api/radio/recordings/${encodeURIComponent(name)}`
export const duration = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

/** Pistes enregistrees (data/recordings) : lecture, telechargement, suppression. */
export function Recordings({ refresh }: { refresh: unknown }) {
  const [list, setList] = useState<Recording[]>([])
  const load = () => api<{ recordings: Recording[] }>('/api/radio/recordings', undefined)
    .then((d) => setList(d.recordings)).catch(() => {})
  useEffect(() => { load() }, [refresh])

  const remove = async (name: string) => {
    if (!window.confirm(`Supprimer ${name} ?`)) return
    await api(url(name), {}, 'DELETE').catch(() => {})
    load()
  }

  return (
    <Card title="Enregistrements" className="radio-recs" aside={<span className="sub">{list.length}</span>}>
      {list.length === 0 ? <p className="hint">Aucun enregistrement.</p> : (
        <div className="rec-list">{list.map((r) => (
          <div key={r.name} className="rec-row">
            <span className="rec-name mono">{r.name.replace(/\.wav$/, '')}</span>
            <span className="mono sub">{duration(r.seconds)}</span>
            <audio controls preload="none" src={url(r.name)} />
            <a className="ghost small" href={`${url(r.name)}?download=true`} download={r.name}>Télécharger</a>
            <button className="ghost small chan-del" title="Supprimer" onClick={() => remove(r.name)}>✕</button>
          </div>
        ))}</div>
      )}
    </Card>
  )
}
