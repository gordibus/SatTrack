import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import { Card, Field } from '../components/Card'
import { StatusPill } from '../components/StatusPill'

interface Sat {
  prn: number; name?: string; elevation_deg: number; azimuth_deg: number
  received?: boolean; cn0_db_hz?: number | null; peak_sigma?: number
  doppler_predicted_hz?: number; doppler_measured_hz?: number | null
}
interface Result {
  at: string; seconds: number; saturation_pct: number; visible: number; received: number
  receiver_offset_hz: number | null; measured_ppm: number | null; satellites: Sat[]
}
interface Watch { until: number; every_s: number; scans: number; next_at?: number }
interface State { running: boolean; step: string; done: number; total: number; error: string | null; result: Result | null; watch: Watch | null }
interface Scan { at: string; measured_ppm: number | null; satellites: Sat[] }

// Une couleur par satellite suivi, stable d'une mesure a l'autre.
const COLORS = ['#1c4f97', '#a3246c', '#1a7343', '#9a5600', '#6b3fa0', '#ad2a22', '#0d7377', '#5c6b00']
const colorOf = (prn: number) => COLORS[prn % COLORS.length]
const hhmm = (iso: string) => new Date(iso).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })

/** Carte du ciel : nord en haut, horizon au bord, zenith au centre. Traces = positions des mesures passees. */
function Sky({ sats, trails }: { sats: Sat[]; trails: Map<number, Sat[]> }) {
  const size = 320
  const c = size / 2
  const r = c - 26
  const xy = (s: Sat) => {
    const rad = r * (1 - Math.max(0, Math.min(90, s.elevation_deg)) / 90)
    const a = ((s.azimuth_deg - 90) * Math.PI) / 180
    return [c + rad * Math.cos(a), c + rad * Math.sin(a)] as const
  }
  return (
    <svg className="dial gps-sky" viewBox={`0 0 ${size} ${size}`} role="img" aria-label="Satellites GPS dans le ciel">
      {[1, 2 / 3, 1 / 3].map((k) => <circle key={k} cx={c} cy={c} r={r * k} className="dial-ring" />)}
      {([['N', 0], ['E', 90], ['S', 180], ['O', 270]] as const).map(([label, deg]) => {
        const t = ((deg - 90) * Math.PI) / 180
        return <text key={label} x={c + (r + 14) * Math.cos(t)} y={c + (r + 14) * Math.sin(t)} className="dial-label">{label}</text>
      })}
      {[...trails.entries()].map(([prn, pts]) => pts.length > 1 && (
        <polyline key={prn} points={pts.map((p) => xy(p).join(',')).join(' ')} fill="none" stroke={colorOf(prn)}
          strokeWidth={2} strokeLinecap="round" opacity={0.75} />
      ))}
      {sats.map((s) => {
        const [x, y] = xy(s)
        return (
          <g key={s.prn}>
            <circle cx={x} cy={y} r={11} className={s.received ? 'gps-dot gps-on' : 'gps-dot'}
              style={s.received && trails.has(s.prn) ? { stroke: colorOf(s.prn) } : undefined} />
            <text x={x} y={y} className="gps-prn">{s.prn}</text>
          </g>
        )
      })}
    </svg>
  )
}

/** Doppler de chaque satellite suivi : points = mesure, ligne = prevision de l'orbite. */
function DopplerChart({ scans, prns }: { scans: Scan[]; prns: number[] }) {
  const W = 720, H = 260, L = 56, R = 12, T = 12, B = 28
  const times = scans.map((s) => new Date(s.at).getTime())
  const t0 = Math.min(...times), t1 = Math.max(...times)
  const values = scans.flatMap((s) => s.satellites.filter((x) => prns.includes(x.prn))
    .flatMap((x) => [x.doppler_predicted_hz ?? 0, ...(x.doppler_measured_hz != null ? [x.doppler_measured_hz] : [])]))
  const lo = Math.min(...values) - 200, hi = Math.max(...values) + 200
  const x = (t: number) => L + ((t - t0) / Math.max(1, t1 - t0)) * (W - L - R)
  const y = (v: number) => T + (1 - (v - lo) / Math.max(1, hi - lo)) * (H - T - B)
  const ticks = Array.from({ length: 5 }, (_, i) => lo + ((hi - lo) * i) / 4)
  return (
    <svg className="gps-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Doppler mesuré et prévu">
      {ticks.map((v) => (
        <g key={v}>
          <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} className="chart-grid" />
          <text x={L - 8} y={y(v)} className="chart-label" textAnchor="end" dominantBaseline="central">{Math.round(v / 100) * 100}</text>
        </g>
      ))}
      <text x={L} y={H - 8} className="chart-label">{hhmm(scans[0].at)}</text>
      <text x={W - R} y={H - 8} className="chart-label" textAnchor="end">{hhmm(scans[scans.length - 1].at)}</text>
      <text x={12} y={T + 4} className="chart-label" dominantBaseline="hanging">Hz</text>
      {prns.map((prn) => {
        const pts = scans.map((s, i) => ({ t: times[i], sat: s.satellites.find((q) => q.prn === prn) })).filter((p) => p.sat)
        return (
          <g key={prn}>
            <polyline fill="none" stroke={colorOf(prn)} strokeWidth={1.5} opacity={0.55}
              points={pts.map((p) => `${x(p.t)},${y(p.sat!.doppler_predicted_hz ?? 0)}`).join(' ')} />
            {pts.filter((p) => p.sat!.received && p.sat!.doppler_measured_hz != null).map((p) => (
              <circle key={p.t} cx={x(p.t)} cy={y(p.sat!.doppler_measured_hz!)} r={4} fill={colorOf(prn)} />
            ))}
          </g>
        )
      })}
    </svg>
  )
}

/** Une colonne par mesure, une ligne par satellite : vert = recu (plus vif = plus fort). */
function Grid({ scans }: { scans: Scan[] }) {
  const prns = [...new Set(scans.flatMap((s) => s.satellites.map((x) => x.prn)))].sort((a, b) => a - b)
  const shown = scans.slice(-40)
  return (
    <div className="gps-grid" style={{ gridTemplateColumns: `52px repeat(${shown.length}, minmax(14px, 34px))` }}>
      <span />
      {shown.map((s, i) => <span key={s.at} className="gps-grid-time mono">{i % 4 === 0 ? hhmm(s.at) : ''}</span>)}
      {prns.map((prn) => (
        <Fragment key={prn}>
          <span className="mono gps-grid-prn">PRN {prn}</span>
          {shown.map((s) => {
            const sat = s.satellites.find((x) => x.prn === prn)
            const level = sat?.received ? Math.max(0.35, Math.min(1, ((sat.cn0_db_hz ?? 15) - 12) / 14)) : 0
            return <span key={s.at} className={sat ? (sat.received ? 'gps-cell gps-cell-on' : 'gps-cell') : 'gps-cell gps-cell-off'}
              style={sat?.received ? { opacity: level } : undefined}
              title={sat ? `${hhmm(s.at)} · PRN ${prn} · ${sat.received ? `${sat.cn0_db_hz?.toFixed(0)} dB-Hz` : 'non reçu'} · ${sat.elevation_deg.toFixed(0)}°`
                : `${hhmm(s.at)} · PRN ${prn} sous l'horizon`} />
          })}
        </Fragment>
      ))}
    </div>
  )
}

export function Gps() {
  const [state, setState] = useState<State | null>(null)
  const [sky, setSky] = useState<Sat[]>([])
  const [scans, setScans] = useState<Scan[]>([])
  const [seconds, setSeconds] = useState(4)
  const [minutes, setMinutes] = useState(30)
  const [error, setError] = useState('')
  const [now, setNow] = useState(() => Date.now())
  const timer = useRef<number | undefined>(undefined)

  const loadHistory = () => api<{ scans: Scan[] }>('/api/gnss/history').then((d) => setScans(d.scans)).catch(() => {})
  const poll = () => api<State>('/api/gnss').then(setState).catch(() => {})
  useEffect(() => {
    poll()
    loadHistory()
    api<{ satellites: Sat[] }>('/api/gnss/sky').then((d) => setSky(d.satellites)).catch((e) => setError((e as Error).message))
    timer.current = window.setInterval(() => { poll(); setNow(Date.now()) }, 1500)
    return () => window.clearInterval(timer.current)
  }, [])
  const lastAt = state?.result?.at
  useEffect(() => { loadHistory() }, [lastAt])

  const start = async (watch: boolean) => {
    setError('')
    try {
      setState(await api<State>('/api/gnss/scan', { seconds, watch_minutes: watch ? minutes : 0, every_s: 120 }))
    } catch (e) { setError((e as Error).message) }
  }
  const stopWatch = () => api<State>('/api/gnss/watch/stop', {}).then(setState).catch(() => {})
  const clear = async () => {
    if (!window.confirm('Effacer toutes les mesures GPS enregistrées ?')) return
    await api('/api/gnss/history', {}, 'DELETE').catch(() => {})
    setScans([])
  }

  // Satellites recus au moins deux fois : ce sont eux qu'on peut suivre.
  const { trails, tracked } = useMemo(() => {
    const byPrn = new Map<number, Sat[]>()
    for (const s of scans) for (const sat of s.satellites) if (sat.received) byPrn.set(sat.prn, [...(byPrn.get(sat.prn) ?? []), sat])
    const kept = new Map([...byPrn.entries()].filter(([, pts]) => pts.length >= 2))
    return { trails: kept, tracked: [...kept.keys()].sort((a, b) => a - b) }
  }, [scans])

  const res = state?.result ?? null
  const shown = res ? res.satellites : sky
  const watch = state?.watch ?? null
  const waiting = watch?.next_at && state?.step.startsWith('En attente') ? Math.max(0, Math.round(watch.next_at - now / 1000)) : null
  const busyLabel = !state?.running ? '' : waiting !== null ? `Prochaine mesure dans ${waiting} s`
    : `${state.step || 'Recherche…'}${state.total && state.done < state.total ? ` · ${state.done}/${state.total}` : ''}`
  const progress = state?.running && waiting === null && state.total ? (state.done / state.total) * 100 : null
  // Bilan de l'historique : combien de mesures ont recu quelque chose, quels satellites.
  const summary = useMemo(() => {
    const hits = scans.filter((s) => s.satellites.some((x) => x.received)).length
    const prns = new Set(scans.flatMap((s) => s.satellites.filter((x) => x.received).map((x) => x.prn)))
    return { hits, prns: [...prns].sort((a, b) => a - b) }
  }, [scans])
  return (
    <div className="page gps">
      {(error || state?.error) && <p className="banner banner-warn">{error || state?.error}</p>}
      <div className="gps-top">
        <Card title="Satellites GPS" aside={
          <StatusPill tone={state?.running ? 'warn' : res ? (res.received ? 'ok' : 'off') : 'idle'}
            label={watch ? `Suivi · ${watch.scans} mesure${watch.scans > 1 ? 's' : ''}` : state?.running ? 'Recherche…'
              : res ? `${res.received} reçu${res.received > 1 ? 's' : ''} sur ${res.visible}` : 'Pas encore cherché'} />}>
          <Sky sats={shown} trails={trails} />
          <div className="gps-actions">
            <label>Capture<select value={seconds} disabled={state?.running} onChange={(e) => setSeconds(Number(e.target.value))}>
              {[2, 4, 8].map((s) => <option key={s} value={s}>{s} s</option>)}</select></label>
            <button className="plan" disabled={state?.running} onClick={() => start(false)}>Chercher</button>
            <label>Suivi<select value={minutes} disabled={state?.running} onChange={(e) => setMinutes(Number(e.target.value))}>
              {[10, 30, 60, 120].map((m) => <option key={m} value={m}>{m} min</option>)}</select></label>
            {watch
              ? <button className="rec rec-on" onClick={stopWatch}>■ Arrêter le suivi</button>
              : <button className="plan" disabled={state?.running} onClick={() => start(true)}>Suivre</button>}
          </div>
          {state?.running && <div className="gps-progress">
            <span className="hint">{busyLabel}</span>
            {progress !== null && <span className="ant-bar"><span className="ant-fill ant-bon" style={{ width: `${progress}%` }} /></span>}
          </div>}
        </Card>

        <Card title="Dernière mesure">
          {!res ? <p className="hint">{sky.length} satellites GPS sont au-dessus de l'horizon en ce moment.</p> : <>
            <div className="fields">
              <Field label="Heure" value={new Date(res.at).toLocaleTimeString('fr-FR')} mono />
              <Field label="Reçus" value={`${res.received} / ${res.visible}`} mono />
              <Field label="Erreur du HackRF" mono
                value={res.measured_ppm !== null ? `${res.measured_ppm > 0 ? '+' : ''}${res.measured_ppm} ppm` : '—'} />
            </div>
            <table className="table gps-table">
              <thead><tr><th>PRN</th><th>Hauteur</th><th>Azimut</th><th>Signal</th><th>Doppler mesuré / prévu</th></tr></thead>
              <tbody>{res.satellites.map((s) => (
                <tr key={s.prn} className={s.received ? '' : 'gps-miss'}>
                  <td className="mono">{s.prn}</td>
                  <td className="mono">{s.elevation_deg.toFixed(0)}°</td>
                  <td className="mono">{s.azimuth_deg.toFixed(0)}°</td>
                  <td className="mono">{s.received ? `${s.cn0_db_hz?.toFixed(0)} dB-Hz` : 'non reçu'}</td>
                  <td className="mono">{s.received && s.doppler_measured_hz != null ? `${s.doppler_measured_hz} / ` : '— / '}{s.doppler_predicted_hz} Hz</td>
                </tr>
              ))}</tbody>
            </table>
            {res.received === 0 && <p className="note">Aucun satellite reçu sur cette mesure.</p>}
          </>}
        </Card>
      </div>

      <Card title="Suivi dans le temps" className="gps-track" aside={scans.length > 0 &&
        <button className="ghost small" onClick={clear}>Effacer ({scans.length})</button>}>
        {scans.length === 0
          ? <p className="hint">Lance « Suivre » : une mesure toutes les 2 minutes.</p>
          : <>
            <div className="fields">
              <Field label="Mesures" value={scans.length} mono />
              <Field label="Avec réception" value={`${summary.hits} / ${scans.length}`} mono />
              <Field label="Satellites reçus" value={summary.prns.length ? summary.prns.map((p) => `PRN ${p}`).join(', ') : '—'} mono />
            </div>
            <Grid scans={scans} />
          </>}
        {tracked.length > 0 && <>
            <div className="gps-legend">{tracked.map((prn) => (
              <span key={prn}><i style={{ background: colorOf(prn) }} />PRN {prn} · {trails.get(prn)!.length} mesures</span>
            ))}<span className="sub">ligne : Doppler prévu par l'orbite · points : Doppler mesuré</span></div>
            <DopplerChart scans={scans} prns={tracked} />
          </>}
      </Card>
    </div>
  )
}
