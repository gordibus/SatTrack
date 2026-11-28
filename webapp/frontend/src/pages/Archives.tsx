import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { captureDate, imageUrl, size, type Recordings } from './files'

export function Archives({ onDecode, onSecurity }: {
  onDecode: (name: string) => void
  onSecurity: (name: string, kind: 'iq' | 'image') => void
}) {
  const [recs, setRecs] = useState<Recordings | null>(null)
  const [message, setMessage] = useState<{ tone: 'ok' | 'warn'; text: string } | null>(null)
  const [viewer, setViewer] = useState<string | null>(null)

  const load = useCallback(() => api<Recordings>('/api/recordings').then(setRecs)
    .catch((e) => setMessage({ tone: 'warn', text: (e as Error).message })), [])
  useEffect(() => { load() }, [load])

  const report = async () => {
    try {
      await api('/api/archives/report', {})
      window.open('/api/archives/report', '_blank')
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }

  return (
    <div className="page">
      <div className="toolbar">
        <div className="next">
          {recs && <>
            <span className="next-label">{recs.raw_dir}</span>
            <span className="next-name mono">{size(recs.total_bytes)}</span>
            <span className="next-label">({recs.recordings.length} fichiers) · {recs.processed_dir} : {recs.image_count} image(s)</span>
          </>}
        </div>
        <div className="toolbar-right">
          <button className="ghost" onClick={load}>Actualiser</button>
          <button className="ghost" onClick={report}>Rapport HTML</button>
        </div>
      </div>
      {message && <p className={message.tone === 'ok' ? 'banner banner-ok' : 'banner banner-warn'}>{message.text}</p>}

      {recs === null ? <p className="empty">Chargement…</p> : recs.recordings.length === 0 ? <p className="empty">Aucun enregistrement.</p> : (
        <table className="table">
          <thead><tr><th>Capture</th><th>Date</th><th>Taille</th><th>Fréquence</th><th>Gain</th><th>Image</th><th>Lisible</th><th /></tr></thead>
          <tbody>
            {recs.recordings.map((r) => {
              const read = r.readability?.status
              return (
                <tr key={r.name} className="row">
                  <td><div className="sat">{r.satellite_name ?? '?'}</div><div className="sub mono">{r.name}</div></td>
                  <td>{captureDate(r)}</td>
                  <td className="mono">{size(r.size_bytes)}</td>
                  <td className="mono">{r.center_freq_hz ? `${(r.center_freq_hz / 1e6).toFixed(3)} MHz` : '—'}</td>
                  <td className="mono">{r.gain_db != null ? `${r.gain_db.toFixed(0)} dB` : '—'}</td>
                  <td>{r.images.length ? <button className="thumb-btn" onClick={() => setViewer(r.images[0])}>
                    <img src={imageUrl(r.images[0])} alt="" /></button> : <span className="sub">—</span>}</td>
                  <td>{read ? <span className={read.startsWith('OK') ? 'ok-text' : 'bad-text'}>{read.startsWith('OK') ? '✓ ' : '✗ '}{read}</span> : <span className="sub">—</span>}</td>
                  <td className="actions">
                    <button className="plan" onClick={() => onDecode(r.name)}>Décoder</button>
                    <button className="ghost" onClick={() => onSecurity(r.images[0] ?? r.name, r.images[0] ? 'image' : 'iq')}>Sécurité</button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}

      {viewer && (
        <div className="viewer" onClick={() => setViewer(null)}>
          <img src={imageUrl(viewer)} alt={viewer} />
          <span className="mono">{viewer} — clique pour fermer</span>
        </div>
      )}
    </div>
  )
}
