import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { StatusPill, type Tone } from '../components/StatusPill'

interface Task {
  task_id: string
  satellite_name: string
  norad_id: number
  start_utc: string
  duration_s: number
  center_freq_hz: number
  sample_rate_hz: number
  lna_gain_db: number | null
  vga_gain_db: number | null
  amplifier: boolean
  status: 'attente' | 'en_cours' | 'termine' | 'annule'
  output_name: string | null
  seconds_until_start: number
}

const STATUS: Record<Task['status'], [Tone, string]> = {
  attente: ['idle', 'En attente'],
  en_cours: ['warn', 'En cours'],
  termine: ['ok', 'Terminée'],
  annule: ['off', 'Annulée'],
}

const when = (iso: string) => new Date(iso).toLocaleString('fr-FR', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
const dur = (s: number) => `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, '0')}`

function countdown(iso: string, now: number): string {
  const s = Math.round((Date.parse(iso) - now) / 1000)
  if (s <= 0) return 'maintenant'
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return h ? `dans ${h} h ${String(m).padStart(2, '0')}` : `dans ${m} min ${String(s % 60).padStart(2, '0')}`
}

export function Planned({ now, onOpenActive }: { now: number; onOpenActive: () => void }) {
  const [tasks, setTasks] = useState<Task[] | null>(null)
  const [scheduler, setScheduler] = useState(true)
  const [captureActive, setCaptureActive] = useState(false)
  const [history, setHistory] = useState(false)
  const [message, setMessage] = useState<{ tone: 'ok' | 'warn'; text: string } | null>(null)

  const load = useCallback(() => {
    api<{ tasks: Task[]; scheduler_enabled: boolean; capture_active: boolean }>('/api/planned')
      .then((d) => { setTasks(d.tasks); setScheduler(d.scheduler_enabled); setCaptureActive(d.capture_active) })
      .catch((e) => setMessage({ tone: 'warn', text: (e as Error).message }))
  }, [])

  useEffect(() => {
    load()
    const id = window.setInterval(load, 3000)
    return () => window.clearInterval(id)
  }, [load])

  const act = async (fn: () => Promise<unknown>, ok?: string) => {
    try {
      await fn()
      if (ok) setMessage({ tone: 'ok', text: ok })
      load()
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }

  const upcoming = (tasks ?? []).filter((t) => t.status === 'attente' || t.status === 'en_cours')
  const past = (tasks ?? []).filter((t) => t.status === 'termine' || t.status === 'annule').reverse()
  const next = upcoming.find((t) => t.status === 'attente')

  return (
    <div className="page">
      <div className="toolbar">
        <div className="next">
          {next ? (
            <>
              <span className="next-label">Prochaine capture</span>
              <span className="next-name">{next.satellite_name}</span>
              <span className="next-when mono">{countdown(next.start_utc, now)}</span>
            </>
          ) : <span className="next-label">Aucune capture en attente — planifie depuis l'onglet Passages.</span>}
        </div>
        <label className="check" title="Démarre automatiquement chaque tâche à l'heure du passage, monture pré-positionnée 2 min avant">
          <input type="checkbox" checked={scheduler}
            onChange={(e) => act(() => api('/api/planned/scheduler', { enabled: e.target.checked }))} />
          Déclenchement automatique
        </label>
      </div>

      {message && <p className={message.tone === 'ok' ? 'banner banner-ok' : 'banner banner-warn'}>{message.text}</p>}
      {!scheduler && <p className="banner banner-warn">Déclenchement automatique désactivé : les tâches ne partiront pas toutes seules.</p>}

      {tasks === null ? <p className="empty">Chargement…</p> : upcoming.length === 0 ? (
        <p className="empty">File d'attente vide.</p>
      ) : (
        <table className="table">
          <thead>
            <tr><th>Satellite</th><th>Début</th><th>Départ</th><th>Durée</th><th>Fréquence HackRF</th><th>Gains</th><th>Statut</th><th /></tr>
          </thead>
          <tbody>
            {upcoming.map((t) => {
              const [tone, label] = STATUS[t.status]
              return (
                <tr key={t.task_id} className="row">
                  <td><div className="sat">{t.satellite_name}</div><div className="sub mono">#{t.norad_id} · {t.task_id}</div></td>
                  <td>{when(t.start_utc)}<div className="sub mono">{new Date(t.start_utc).toISOString().slice(11, 19)} UTC</div></td>
                  <td className="mono">{t.status === 'en_cours' ? '—' : countdown(t.start_utc, now)}</td>
                  <td className="mono">{dur(t.duration_s)}</td>
                  <td className="mono">{(t.center_freq_hz / 1e6).toFixed(3)} MHz<div className="sub">{(t.sample_rate_hz / 1e6).toFixed(3)} MS/s</div></td>
                  <td className="mono">LNA {t.lna_gain_db ?? '—'} · VGA {t.vga_gain_db ?? '—'}{t.amplifier ? ' · ampli' : ''}</td>
                  <td><StatusPill tone={tone} label={label} /></td>
                  <td className="actions">
                    {t.status === 'en_cours' ? (
                      <button className="plan" onClick={onOpenActive}>Voir</button>
                    ) : (
                      <button className="plan" disabled={captureActive}
                        onClick={() => act(() => api(`/api/planned/${t.task_id}/start`, {}), `${t.satellite_name} : capture lancée.`)}>
                        Lancer maintenant
                      </button>
                    )}
                    <button className="ghost danger" onClick={() => act(() => api(`/api/planned/${t.task_id}/cancel`, {}),
                      `${t.satellite_name} : tâche annulée.`)}>Annuler</button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}

      <button className="ghost history-toggle" onClick={() => setHistory((v) => !v)}>
        {history ? '▾' : '▸'} Historique ({past.length})
      </button>
      {history && past.length > 0 && (
        <table className="table">
          <thead><tr><th>Satellite</th><th>Début</th><th>Durée</th><th>Fréquence</th><th>Fichier</th><th>Statut</th></tr></thead>
          <tbody>
            {past.map((t) => {
              const [tone, label] = STATUS[t.status]
              return (
                <tr key={t.task_id}>
                  <td className="sat">{t.satellite_name}</td>
                  <td>{when(t.start_utc)}</td>
                  <td className="mono">{dur(t.duration_s)}</td>
                  <td className="mono">{(t.center_freq_hz / 1e6).toFixed(3)} MHz</td>
                  <td className="mono sub">{t.output_name ?? '—'}</td>
                  <td><StatusPill tone={tone} label={label} /></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      <p className="hint">Mêmes tâches que le TUI (data/scheduled_tasks.json). N'ouvre pas le dashboard du TUI en même temps que la web app : les deux déclencheraient la même capture.</p>
    </div>
  )
}
