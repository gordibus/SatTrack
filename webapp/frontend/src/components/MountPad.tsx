import { useState } from 'react'
import type { MountStatus } from '../types'
import { Card } from './Card'

const STEPS = [1, 5, 15, 45] as const

async function post(path: string, body?: unknown): Promise<string | null> {
  try {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (res.ok) return null
    const data = await res.json().catch(() => ({}))
    return (data as { detail?: string }).detail ?? `erreur ${res.status}`
  } catch {
    return 'backend injoignable'
  }
}

function describe(result: string): string {
  if (!result) return ''
  if (result === 'OK') return 'Arrivée à la position demandée.'
  if (result === 'STOP') return 'Arrêtée par STOP.'
  return result.replace(/^ERROR:/, 'Erreur : ')
}

/** Manette : jog, points cardinaux, aller-a, retour au zero et STOP. */
export function MountPad({ mount }: { mount: MountStatus }) {
  const [step, setStep] = useState<(typeof STEPS)[number]>(5)
  const [az, setAz] = useState('180')
  const [el, setEl] = useState('10')
  const [error, setError] = useState<string | null>(null)

  const moving = mount.state === 'en mouvement'
  const ready = mount.state === 'connecte' && !moving
  const elNow = mount.elevation_deg ?? 10
  const keepEl = Math.max(1, Math.round(elNow * 10) / 10)

  const send = async (path: string, body?: unknown) => setError(await post(path, body))
  const jog = (dAz: number, dEl: number) => send('/api/mount/jog', { d_azimuth_deg: dAz, d_elevation_deg: dEl })
  const goto = (a: number, e: number) => send('/api/mount/goto', { azimuth_deg: a, elevation_deg: e })

  return (
    <Card title="Manette" className="area-pad" aside={moving ? <span className="moving">{mount.action}</span> : undefined}>
      <button className="stop" onClick={() => send('/api/mount/stop')}>STOP</button>

      <div className="pad-row">
        <div className="dpad" aria-label="Déplacement relatif">
          <span />
          <button disabled={!ready} onClick={() => jog(0, step)} aria-label={`Monter de ${step}°`}>▲</button>
          <span />
          <button disabled={!ready} onClick={() => jog(-step, 0)} aria-label={`Gauche de ${step}°`}>◀</button>
          <span className="dpad-step mono">{step}°</span>
          <button disabled={!ready} onClick={() => jog(step, 0)} aria-label={`Droite de ${step}°`}>▶</button>
          <span />
          <button disabled={!ready} onClick={() => jog(0, -step)} aria-label={`Descendre de ${step}°`}>▼</button>
          <span />
        </div>

        <div className="pad-side">
          <div className="seg" role="group" aria-label="Pas">
            {STEPS.map((s) => (
              <button key={s} className={s === step ? 'seg-on' : ''} onClick={() => setStep(s)}>{s}°</button>
            ))}
          </div>
          <div className="cardinals">
            {([['N', 0], ['E', 90], ['S', 180], ['O', 270]] as const).map(([label, a]) => (
              <button key={label} disabled={!ready} onClick={() => goto(a, keepEl)} title={`AZ ${a}°, hauteur actuelle`}>
                {label}
              </button>
            ))}
          </div>
          <button className="home" disabled={!ready} onClick={() => send('/api/mount/home')}>Zéro (N, horizontale)</button>
        </div>
      </div>

      <form className="goto" onSubmit={(e) => { e.preventDefault(); goto(Number(az), Number(el)) }}>
        <label>Azimut<input className="mono" inputMode="decimal" value={az} onChange={(e) => setAz(e.target.value)} /></label>
        <label>Hauteur<input className="mono" inputMode="decimal" value={el} onChange={(e) => setEl(e.target.value)} /></label>
        <button type="submit" disabled={!ready || Number.isNaN(Number(az)) || Number.isNaN(Number(el))}>Aller</button>
      </form>

      {error && <p className="note">{error}</p>}
      {!error && mount.last_result && !moving && <p className="hint">{describe(mount.last_result)}</p>}
      <p className="hint">
        La monture ne traverse pas le nord : pour passer de 350° à 10°, elle repart dans l'autre sens par le sud.
        Hauteur limitée à 1–88°.
      </p>
    </Card>
  )
}
