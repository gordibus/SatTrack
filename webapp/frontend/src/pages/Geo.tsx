import { useEffect, useState } from 'react'
import { api, cardinal } from '../api'
import { Card, Field } from '../components/Card'
import { StatusPill } from '../components/StatusPill'
import type { Status } from '../types'

export interface GeoSat {
  norad_id: number
  satellite_name: string
  downlink: string
  azimuth_deg: number | null
  elevation_deg: number | null
  visible: boolean
  error: string | null
  category: string
  category_label: string
}

/** Geostationnaires : position fixe dans le ciel, pointage direct de la monture. */
export function Geo({ status, category }: { status: Status | null; category: string }) {
  const [sats, setSats] = useState<GeoSat[] | null>(null)
  const [message, setMessage] = useState<{ tone: 'ok' | 'warn'; text: string } | null>(null)

  useEffect(() => {
    api<GeoSat[]>('/api/geo').then(setSats).catch((e) => setMessage({ tone: 'warn', text: (e as Error).message }))
  }, [])

  const ready = status?.mount.state === 'connecte'
  const point = async (s: GeoSat) => {
    if (s.azimuth_deg === null || s.elevation_deg === null) return
    try {
      await api('/api/mount/goto', { azimuth_deg: s.azimuth_deg, elevation_deg: s.elevation_deg })
      setMessage({ tone: 'ok', text: `Monture en route vers ${s.satellite_name} (${s.azimuth_deg.toFixed(1)}° / ${s.elevation_deg.toFixed(1)}°) — suivi sur le Dashboard.` })
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }

  const list = (sats ?? []).filter((s) => category === 'all' || s.category === category)

  return (
    <>
      {message && <p className={message.tone === 'ok' ? 'banner banner-ok' : 'banner banner-warn'}>{message.text}</p>}
      {sats === null ? <p className="empty">Calcul des positions…</p> : list.length === 0 ? (
        <p className="empty">Aucun géostationnaire dans cette catégorie.</p>
      ) : (
        <div className="grid geo-grid">
          {list.map((s) => (
            <Card key={s.norad_id} title={s.satellite_name}
              aside={<StatusPill tone={s.visible ? 'ok' : 'idle'} label={s.visible ? 'Visible' : 'Sous l\'horizon'} />}>
              <div className="geo-pos">
                <div className="big"><span className="big-label">Azimut</span>
                  <span className="big-value mono">{s.azimuth_deg !== null ? `${s.azimuth_deg.toFixed(1)}°` : '—'}</span>
                  <span className="big-sub">{s.azimuth_deg !== null ? cardinal(s.azimuth_deg) : ''}</span></div>
                <div className="big"><span className="big-label">Hauteur</span>
                  <span className="big-value mono">{s.elevation_deg !== null ? `${s.elevation_deg.toFixed(1)}°` : '—'}</span></div>
              </div>
              <div className="fields">
                <Field label="Catégorie" value={s.category_label} />
                <Field label="NORAD" value={`#${s.norad_id}`} mono />
                <Field label="Liaison descendante" value={s.downlink} />
              </div>
              {s.error && <p className="note">{s.error}</p>}
              <button className="plan geo-point" disabled={!ready || !s.visible || (s.elevation_deg ?? 0) < 1}
                onClick={() => point(s)}>Pointer la monture</button>
            </Card>
          ))}
        </div>
      )}
      <p className="hint">Un géostationnaire ne se lève ni ne se couche : il suffit de pointer une fois. Aucun n'émet sur 137 MHz — il faut une parabole et l'équipement de la bande indiquée.</p>
    </>
  )
}
