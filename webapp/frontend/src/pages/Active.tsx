import { useEffect, useRef, useState } from 'react'
import { api, cardinal } from '../api'
import { Card, Field } from '../components/Card'
import { SkyTrack, type TrackPoint } from '../components/SkyTrack'
import { StatusPill } from '../components/StatusPill'
import type { Status } from '../types'

interface Live {
  active: boolean
  scheduler_enabled: boolean
  last: { satellite_name: string; result: string; output_file: string | null; log: string[] } | null
  task?: { task_id: string; satellite_name: string; norad_id: number; start_utc: string; duration_s: number; center_freq_hz: number }
  elapsed_s?: number
  remaining_s?: number
  power_dbfs?: number | null
  mib?: number
  doppler_hz?: number | null
  sat_azimuth_deg?: number | null
  sat_elevation_deg?: number | null
  rotator_target?: [number, number] | null
  rotator_msg?: string
  output_file?: string | null
  auto_decode?: boolean
  log?: string[]
  trajectory?: TrackPoint[]
}

const mmss = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

function Log({ lines }: { lines: string[] }) {
  const ref = useRef<HTMLPreElement>(null)
  useEffect(() => { ref.current?.scrollTo({ top: ref.current.scrollHeight }) }, [lines.length])
  return <pre ref={ref} className="log">{lines.join('\n') || '—'}</pre>
}

export function Active({ status }: { status: Status | null }) {
  const [live, setLive] = useState<Live | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    const tick = () => api<Live>('/api/capture').then((d) => alive && setLive(d)).catch(() => {})
    tick()
    const id = window.setInterval(tick, 1000)
    return () => { alive = false; window.clearInterval(id) }
  }, [])

  if (live === null) return <p className="empty">Chargement…</p>

  if (!live.active || !live.task) {
    return (
      <div className="page">
        <div className="idle">
          <h2>Aucune capture en cours</h2>
          <p>Les captures démarrent toutes seules à l'heure du passage{live.scheduler_enabled ? '' : ' (déclenchement automatique désactivé dans Planifié)'}.</p>
        </div>
        {live.last && (
          <Card title={`Dernière capture : ${live.last.satellite_name}`} aside={<StatusPill tone={live.last.result === 'terminée' ? 'ok' : 'off'} label={live.last.result} />}>
            {live.last.output_file && <p className="mono sub">{live.last.output_file}</p>}
            <Log lines={live.last.log} />
          </Card>
        )}
      </div>
    )
  }

  const t = live.task
  const progress = Math.min(100, ((live.elapsed_s ?? 0) / t.duration_s) * 100)
  const mount = status?.mount.azimuth_deg != null && status.mount.elevation_deg != null && (status.mount.state === 'connecte' || status.mount.state === 'en mouvement')
    ? { az: status.mount.azimuth_deg, el: status.mount.elevation_deg } : null
  const abort = async () => {
    if (!window.confirm(`Arrêter l'enregistrement de ${t.satellite_name} ?`)) return
    try { await api('/api/capture/abort', {}) } catch (e) { setMessage((e as Error).message) }
  }
  const toggleDecode = (on: boolean) => api('/api/capture/auto-decode', { enabled: on }).catch(() => {})

  return (
    <div className="page">
      <div className="rec-head">
        <span className="rec-dot" />
        <div>
          <div className="rec-title">{t.satellite_name} — enregistrement en cours</div>
          <div className="sub mono">tâche {t.task_id} · {live.output_file ?? ''}</div>
        </div>
        <div className="rec-time mono">{mmss(live.elapsed_s ?? 0)} <span className="sub">/ {mmss(t.duration_s)}</span></div>
      </div>
      <div className="progress"><span style={{ width: `${progress}%` }} /></div>
      {message && <p className="banner banner-warn">{message}</p>}

      <div className="active-grid">
        <Card title="Ciel">
          {live.trajectory && live.trajectory.length > 1
            ? <SkyTrack points={live.trajectory} mount={mount}
                current={live.sat_azimuth_deg != null && live.sat_elevation_deg != null ? { az: live.sat_azimuth_deg, el: live.sat_elevation_deg } : null} />
            : <p className="hint">Trajectoire indisponible.</p>}
        </Card>
        <Card title="Signal">
          <div className="fields">
            <Field label="Restant" value={mmss(live.remaining_s ?? 0)} mono />
            <Field label="Puissance" value={live.power_dbfs != null ? `${live.power_dbfs.toFixed(1)} dBfs` : '—'} mono />
            <Field label="Doppler" value={live.doppler_hz != null ? `${(live.doppler_hz / 1000).toFixed(2)} kHz` : '—'} mono />
            <Field label="Fréquence HackRF" value={`${(t.center_freq_hz / 1e6).toFixed(3)} MHz`} mono />
            <Field label="Enregistré" value={`${(live.mib ?? 0).toFixed(0)} Mio`} mono />
            <Field label="Satellite" value={live.sat_azimuth_deg != null && live.sat_elevation_deg != null
              ? `${live.sat_azimuth_deg.toFixed(0)}° ${cardinal(live.sat_azimuth_deg)} / ${live.sat_elevation_deg.toFixed(1)}°` : '—'} mono />
          </div>
        </Card>
        <Card title="Monture">
          <div className="fields">
            <Field label="Cible" value={live.rotator_target ? `${live.rotator_target[0].toFixed(1)}° / ${live.rotator_target[1].toFixed(1)}°` : '—'} mono />
            <Field label="Position" value={mount ? `${mount.az.toFixed(1)}° / ${mount.el.toFixed(1)}°` : '—'} mono />
            <Field label="Réponse" value={live.rotator_msg || '—'} />
          </div>
          <label className="check rec-decode">
            <input type="checkbox" checked={live.auto_decode ?? false} onChange={(e) => toggleDecode(e.target.checked)} />
            Décoder automatiquement à la fin (LRPT)
          </label>
          <button className="stop" onClick={abort}>Arrêter la capture</button>
        </Card>
      </div>

      <Card title="Journal"><Log lines={live.log ?? []} /></Card>
    </div>
  )
}
