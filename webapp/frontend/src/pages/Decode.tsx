import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { Card, Field } from '../components/Card'
import { StatusPill } from '../components/StatusPill'
import { captureDate, imageUrl, size, type Recordings } from './files'

interface DecodeState {
  running: boolean
  file: string | null
  started_at: number | null
  finished_at: number | null
  returncode: number | null
  failed: boolean
  steps: { key: string; label: string; state: 'ok' | 'run' | 'todo' | 'bad' }[]
  frames: { ok: number; total: number; rs_corrections: number } | null
  warnings: string[]
  log: string[]
  images: string[]
}

export function Decode({ preselect }: { preselect: string | null }) {
  const [recs, setRecs] = useState<Recordings | null>(null)
  const [file, setFile] = useState<string>(preselect ?? '')
  const [state, setState] = useState<DecodeState | null>(null)
  const [offset, setOffset] = useState(0)
  const [chunk, setChunk] = useState(50)
  const [maxFrames, setMaxFrames] = useState(200)
  const [error, setError] = useState<string | null>(null)
  const logRef = useRef<HTMLPreElement>(null)

  const loadFiles = useCallback(() => api<Recordings>('/api/recordings').then((r) => {
    setRecs(r)
    setFile((f) => f || r.recordings[0]?.name || '')
  }).catch((e) => setError((e as Error).message)), [])

  useEffect(() => { loadFiles() }, [loadFiles])
  useEffect(() => { if (preselect) setFile(preselect) }, [preselect])
  useEffect(() => {
    let alive = true
    const tick = () => api<DecodeState>('/api/decode').then((s) => alive && setState(s)).catch(() => {})
    tick()
    const id = window.setInterval(tick, 1000)
    return () => { alive = false; window.clearInterval(id) }
  }, [])
  useEffect(() => { logRef.current?.scrollTo({ top: logRef.current.scrollHeight }) }, [state?.log.length])

  const rec = recs?.recordings.find((r) => r.name === file)
  const start = async () => {
    setError(null)
    try { await api('/api/decode/start', { name: file, offset_mb: offset, chunk_mb: chunk, max_frames: maxFrames }) }
    catch (e) { setError((e as Error).message) }
  }
  const stop = () => api('/api/decode/stop', {}).catch(() => {})
  const supported = rec?.protocol?.name.startsWith('LRPT') ?? false
  // ~4 Mo par seconde a 2,048 MS/s (2 octets par echantillon)
  const seconds = rec?.sample_rate_hz ? (chunk * 1024 * 1024) / (2 * rec.sample_rate_hz) : null
  const finished = state && !state.running && state.file && state.finished_at

  return (
    <div className="page">
      <div className="decode-grid">
        <Card title="Fichier IQ">
          <select className="wide-select" value={file} onChange={(e) => setFile(e.target.value)}>
            {recs?.recordings.length === 0 && <option value="">Aucun enregistrement</option>}
            {recs?.recordings.map((r) => (
              <option key={r.name} value={r.name}>{r.satellite_name ?? '?'} · {captureDate(r)} · {size(r.size_bytes)}</option>
            ))}
          </select>
          {rec && (
            <div className="fields">
              <Field label="Protocole" value={rec.protocol ? `${rec.protocol.name} · ${rec.protocol.modulation}` : 'non identifié'} />
              <Field label="Correction d'erreurs" value={rec.protocol?.fec ?? '—'} />
              <Field label="Synchro trame" value={rec.protocol?.frame_sync ?? '—'} />
              <Field label="Centre HackRF" value={rec.center_freq_hz ? `${(rec.center_freq_hz / 1e6).toFixed(3)} MHz` : '—'} mono />
              <Field label="Durée" value={rec.duration_s ? `${Math.round(rec.duration_s / 60)} min` : '—'} mono />
            </div>
          )}
          {rec && !rec.has_sidecar && <p className="note">Sidecar .json absent : protocole et fréquence inconnus.</p>}
          {rec && rec.protocol && !supported && <p className="note">Seul le LRPT (Meteor) a un décodeur complet pour l'instant.</p>}

          <div className="air-gains decode-opts">
            <label>Début (Mo)<input className="mono" type="number" min={0} value={offset} onChange={(e) => setOffset(Number(e.target.value))} /></label>
            <label>Segment (Mo)<input className="mono" type="number" min={1} max={400} value={chunk} onChange={(e) => setChunk(Number(e.target.value))} /></label>
            <label>Trames max<input className="mono" type="number" min={1} value={maxFrames} onChange={(e) => setMaxFrames(Number(e.target.value))} /></label>
          </div>
          {seconds && <p className="hint">Segment ≈ {seconds.toFixed(0)} s de signal. Commence au milieu du passage (signal le plus fort) en augmentant « Début ».</p>}
          {state?.running
            ? <button className="stop" onClick={stop}>Arrêter le décodage</button>
            : <button className="plan air-btn air-start" disabled={!file || !supported} onClick={start}>Décoder</button>}
          {error && <p className="note">{error}</p>}
        </Card>

        <Card title="Pipeline LRPT" aside={state?.running ? <StatusPill tone="warn" label="En cours" />
          : finished ? <StatusPill tone={state!.failed ? 'off' : 'ok'} label={state!.failed ? 'Échec' : 'Terminé'} /> : undefined}>
          {state?.file && <p className="sub mono">{state.file}</p>}
          <ol className="steps">
            {state?.steps.map((s) => (
              <li key={s.key} className={`step step-${s.state}`}>
                <span className="step-icon">{s.state === 'ok' ? '✓' : s.state === 'run' ? '…' : s.state === 'bad' ? '✕' : ''}</span>{s.label}
              </li>
            ))}
          </ol>
          {state?.frames && (
            <div className="fields">
              <Field label="Trames correctes" value={`${state.frames.ok} / ${state.frames.total}`} mono />
              <Field label="Corrections Reed-Solomon" value={state.frames.rs_corrections} mono />
            </div>
          )}
          {state?.warnings.map((w, i) => <p key={i} className="note">{w}</p>)}
        </Card>
      </div>

      {finished && (
        <Card title="Images">
          {state!.images.length === 0
            ? <p className="hint">Aucune image produite (signal trop faible ou pas assez de trames). Les images vont dans data/processed.</p>
            : <div className="gallery">{state!.images.map((img) => (
                <a key={img} href={imageUrl(img)} target="_blank" rel="noreferrer" className="thumb">
                  <img src={imageUrl(img)} alt={img} /><span className="sub mono">{img}</span>
                </a>))}</div>}
        </Card>
      )}

      <Card title="Journal"><pre ref={logRef} className="log">{state?.log.join('\n') || '—'}</pre></Card>
    </div>
  )
}
