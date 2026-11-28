import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import { api, cardinal, type CategoryTable } from '../api'
import { CategoryEditor } from '../components/CategoryEditor'
import { SkyTrack, type TrackPoint } from '../components/SkyTrack'
import type { Status } from '../types'
import { Geo } from './Geo'

export interface Pass {
  id: string
  satellite_name: string
  norad_id: number
  aos_utc: string
  los_utc: string
  culmination_utc: string
  duration_s: number
  max_elevation_deg: number
  aos_azimuth_deg: number
  los_azimuth_deg: number
  freq_mhz: number | null
  modulation: string | null
  decodable: boolean
  antenna_ok?: boolean
  antenna_note?: string
  is_favorite: boolean
  scheduled: boolean
  category: string
  category_label: string
  decoder: string | null
}

function countdown(iso: string, now: number): string {
  const s = Math.round((Date.parse(iso) - now) / 1000)
  if (s <= 0) return 'en cours'
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return h ? `${h} h ${String(m).padStart(2, '0')}` : `${m} min ${String(s % 60).padStart(2, '0')}`
}

function dayLabel(iso: string): string {
  const d = new Date(iso)
  const today = new Date()
  const tomorrow = new Date(today.getTime() + 86_400_000)
  if (d.toDateString() === today.toDateString()) return "Aujourd'hui"
  if (d.toDateString() === tomorrow.toDateString()) return 'Demain'
  return d.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' })
}

const hhmm = (iso: string) => new Date(iso).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })
const elevTone = (el: number) => (el >= 50 ? 'ok' : el >= 20 ? 'warn' : 'idle')

export function Passes({ now, status }: { now: number; status: Status | null }) {
  const [passes, setPasses] = useState<Pass[] | null>(null)
  const [computedAt, setComputedAt] = useState('')
  const [loading, setLoading] = useState(false)
  const [message, setMessage] = useState<{ tone: 'ok' | 'warn'; text: string } | null>(null)
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<'time' | 'name'>('time')
  const [onlyDecodable, setOnlyDecodable] = useState(false)
  const [onlyInBand, setOnlyInBand] = useState(false)
  const [orbit, setOrbit] = useState<'defilant' | 'geostationnaire'>('defilant')
  const [category, setCategory] = useState('all')
  const [catTable, setCatTable] = useState<CategoryTable | null>(null)
  const [editing, setEditing] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const [tracks, setTracks] = useState<Record<string, TrackPoint[]>>({})

  const load = useCallback(async (refresh = false) => {
    setLoading(true)
    try {
      const data = await api<{ computed_at: string; passes: Pass[] }>(`/api/passes${refresh ? '?refresh=true' : ''}`)
      setPasses(data.passes)
      setComputedAt(data.computed_at)
      if (refresh) setMessage({ tone: 'ok', text: `TLE rafraîchis : ${data.passes.length} passages.` })
    } catch (e) {
      setMessage({ tone: 'warn', text: `Calcul impossible : ${(e as Error).message}` })
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])
  useEffect(() => { api<CategoryTable>('/api/categories').then(setCatTable).catch(() => {}) }, [])

  const changeCategory = async (noradId: number, cat: string) => {
    try {
      await api('/api/categories', { norad_id: noradId, category: cat }, 'PUT')
      const table = await api<CategoryTable>('/api/categories')
      setCatTable(table)
      const row = table.satellites.find((x) => x.norad_id === noradId)
      if (row) {
        setPasses((list) => list?.map((x) => (x.norad_id === noradId
          ? { ...x, category: row.category, category_label: row.category_label, decoder: row.decoder } : x)) ?? null)
      }
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }

  const search = async () => {
    if (!query.trim()) return
    setLoading(true)
    try {
      const r = await api<{ satellite_name: string; count: number }>(`/api/passes/search?q=${encodeURIComponent(query)}`)
      setMessage({ tone: 'ok', text: `${r.satellite_name} : ${r.count} passage(s) sur 48 h ajouté(s).` })
      await load()
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
      setLoading(false)
    }
  }

  const toggle = async (p: Pass) => {
    if (open === p.id) return setOpen(null)
    setOpen(p.id)
    if (!tracks[p.id]) {
      const q = new URLSearchParams({ norad_id: String(p.norad_id), aos_utc: p.aos_utc, los_utc: p.los_utc })
      try {
        const pts = await api<TrackPoint[]>(`/api/passes/track?${q}`)
        setTracks((t) => ({ ...t, [p.id]: pts }))
      } catch { /* la ligne reste ouverte sans trace */ }
    }
  }

  const ref = (p: Pass) => ({ norad_id: p.norad_id, satellite_name: p.satellite_name, aos_utc: p.aos_utc, los_utc: p.los_utc })

  const favorite = async (p: Pass) => {
    try {
      const r = await api<{ is_favorite: boolean }>('/api/favorites/toggle', ref(p))
      setPasses((list) => list?.map((x) => (x.norad_id === p.norad_id ? { ...x, is_favorite: r.is_favorite } : x)) ?? null)
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }

  const schedule = async (p: Pass) => {
    try {
      await api('/api/planned', ref(p))
      setPasses((list) => list?.map((x) => (x.id === p.id ? { ...x, scheduled: true } : x)) ?? null)
      setMessage({ tone: 'ok', text: `${p.satellite_name} planifié à ${hhmm(p.aos_utc)} (onglet Planifié).` })
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }

  const rows = useMemo(() => {
    let list = (passes ?? []).filter((p) => (!onlyDecodable || p.decodable) && (!onlyInBand || p.antenna_ok !== false)
      && (category === 'all' || p.category === category))
    if (sort === 'name') list = [...list].sort((a, b) => a.satellite_name.localeCompare(b.satellite_name) || a.aos_utc.localeCompare(b.aos_utc))
    return list
  }, [passes, sort, onlyDecodable, onlyInBand, category])

  const mount = status?.mount.state === 'connecte' && status.mount.azimuth_deg !== null && status.mount.elevation_deg !== null
    ? { az: status.mount.azimuth_deg, el: status.mount.elevation_deg } : null

  let lastDay = ''

  return (
    <div className="passes">
      <div className="toolbar">
        <div className="seg seg-strong" role="group" aria-label="Orbite">
          <button className={orbit === 'defilant' ? 'seg-on' : ''} onClick={() => setOrbit('defilant')}>Défilants</button>
          <button className={orbit === 'geostationnaire' ? 'seg-on' : ''} onClick={() => setOrbit('geostationnaire')}>Géostationnaires</button>
        </div>
        <div className="chips" role="group" aria-label="Catégorie">
          <button className={category === 'all' ? 'chip chip-on' : 'chip'} onClick={() => setCategory('all')}>Toutes</button>
          {catTable?.categories.map((c) => (
            <button key={c.key} className={category === c.key ? 'chip chip-on' : 'chip'} onClick={() => setCategory(c.key)}>{c.label}</button>
          ))}
          <button className={editing ? 'chip chip-gear chip-on' : 'chip chip-gear'} onClick={() => setEditing((v) => !v)}
            title="Régler la catégorie de chaque satellite">⚙ Catégories</button>
        </div>
      </div>

      {editing && catTable && <CategoryEditor table={catTable} onChange={changeCategory} />}

      {orbit === 'geostationnaire' ? <Geo status={status} category={category} /> : (<>
      <div className="toolbar">
        <form className="search" onSubmit={(e) => { e.preventDefault(); search() }}>
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Nom ou NORAD ID (ex. METEOR-M2 3, 57166)" />
          <button type="submit" disabled={loading || !query.trim()}>Chercher</button>
        </form>
        <div className="toolbar-right">
          <div className="seg" role="group" aria-label="Tri">
            <button className={sort === 'time' ? 'seg-on' : ''} onClick={() => setSort('time')}>Prochain passage</button>
            <button className={sort === 'name' ? 'seg-on' : ''} onClick={() => setSort('name')}>A → Z</button>
          </div>
          <label className="check"><input type="checkbox" checked={onlyDecodable} onChange={(e) => setOnlyDecodable(e.target.checked)} />Décodables</label>
          <label className="check" title="Masque les satellites hors de la bande de l'antenne branchée">
            <input type="checkbox" checked={onlyInBand} onChange={(e) => setOnlyInBand(e.target.checked)} />Dans la bande de l'antenne</label>
          <button className="ghost" onClick={() => load(true)} disabled={loading}>{loading ? 'Calcul…' : 'Rafraîchir TLE'}</button>
        </div>
      </div>

      {message && <p className={message.tone === 'ok' ? 'banner banner-ok' : 'banner banner-warn'}>{message.text}</p>}

      {passes === null ? (
        <p className="empty">{loading ? 'Calcul des passages (téléchargement des TLE)…' : 'Aucune donnée.'}</p>
      ) : rows.length === 0 ? (
        <p className="empty">{(passes?.length ?? 0) > 0
          ? 'Aucun passage ne correspond aux filtres.'
          : 'Aucun passage au-dessus de 10° dans les prochaines 24 h.'}</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th aria-label="Favori" />
              <th>Satellite</th>
              <th>Début</th>
              <th>Dans</th>
              <th>Durée</th>
              <th>Hauteur max</th>
              <th>Trajet</th>
              <th>Fréquence</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((p) => {
              const day = dayLabel(p.aos_utc)
              const header = sort === 'time' && day !== lastDay
              lastDay = day
              const isOpen = open === p.id
              return (
                <Fragment key={p.id}>
                  {header && <tr className="day"><td colSpan={9}>{day}</td></tr>}
                  <tr className={isOpen ? 'row row-open' : 'row'} onClick={() => toggle(p)}>
                    <td>
                      <button className={p.is_favorite ? 'star star-on' : 'star'} aria-label="Favori"
                        onClick={(e) => { e.stopPropagation(); favorite(p) }}>★</button>
                    </td>
                    <td>
                      <div className="sat">{p.satellite_name}</div>
                      <div className="sub mono">#{p.norad_id}
                        <span className={`tag tag-cat tag-${p.category}`}>{p.category_label}</span>
                        {p.decodable && p.decoder && <span className="tag">décodable · {p.decoder.toUpperCase()}</span>}
                        {p.antenna_ok === false && <span className="tag tag-warn" title={p.antenna_note}>antenne hors bande</span>}
                      </div>
                    </td>
                    <td className="mono">{hhmm(p.aos_utc)}<div className="sub">{new Date(p.aos_utc).toISOString().slice(11, 16)} UTC</div></td>
                    <td className="mono">{countdown(p.aos_utc, now)}</td>
                    <td className="mono">{Math.floor(p.duration_s / 60)} min {String(p.duration_s % 60).padStart(2, '0')}</td>
                    <td>
                      <div className="elev">
                        <span className={`elev-bar elev-${elevTone(p.max_elevation_deg)}`} style={{ width: `${(p.max_elevation_deg / 90) * 100}%` }} />
                      </div>
                      <span className="mono">{p.max_elevation_deg.toFixed(0)}°</span>
                    </td>
                    <td className="mono">{cardinal(p.aos_azimuth_deg)} → {cardinal(p.los_azimuth_deg)}</td>
                    <td className="mono">{p.freq_mhz ? `${p.freq_mhz.toFixed(3)} MHz` : '—'}</td>
                    <td>
                      <button className={p.scheduled ? 'plan plan-done' : 'plan'} disabled={p.scheduled}
                        onClick={(e) => { e.stopPropagation(); schedule(p) }}>
                        {p.scheduled ? 'Planifié ✓' : 'Planifier'}
                      </button>
                    </td>
                  </tr>
                  {isOpen && (
                    <tr className="detail">
                      <td colSpan={9}>
                        <div className="detail-body">
                          {tracks[p.id] ? <SkyTrack points={tracks[p.id]} mount={mount} /> : <div className="track track-loading">Trajectoire…</div>}
                          <div className="fields">
                            <div className="field"><span className="field-label">Lever</span><span className="field-value mono">{hhmm(p.aos_utc)} · {p.aos_azimuth_deg.toFixed(0)}° {cardinal(p.aos_azimuth_deg)}</span></div>
                            <div className="field"><span className="field-label">Culmination</span><span className="field-value mono">{hhmm(p.culmination_utc)} · {p.max_elevation_deg.toFixed(1)}°</span></div>
                            <div className="field"><span className="field-label">Coucher</span><span className="field-value mono">{hhmm(p.los_utc)} · {p.los_azimuth_deg.toFixed(0)}° {cardinal(p.los_azimuth_deg)}</span></div>
                            <div className="field"><span className="field-label">Modulation</span><span className="field-value">{p.modulation ?? '—'}</span></div>
                          </div>
                          <ul className="legend">
                            <li><span className="dot dot-aos" />lever</li>
                            <li><span className="dot dot-los" />coucher</li>
                            {mount && <li><span className="dot dot-mount" />monture</li>}
                          </ul>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      )}
      {computedAt && <p className="hint">Calculé à {new Date(computedAt).toLocaleTimeString('fr-FR')} · passages au-dessus de 10° · favoris ★ partagés avec le TUI.</p>}
      </>)}
    </div>
  )
}
