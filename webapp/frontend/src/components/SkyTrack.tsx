export interface TrackPoint {
  t: number
  az: number
  el: number
}

const SIZE = 260
const C = SIZE / 2
const R = C - 24

function xy(az: number, el: number): [number, number] {
  const r = R * (1 - Math.max(0, Math.min(90, el)) / 90)
  const a = ((az - 90) * Math.PI) / 180
  return [C + r * Math.cos(a), C + r * Math.sin(a)]
}

/** Trajectoire d'un passage sur le ciel (N en haut, horizon au bord, zenith au centre). */
export function SkyTrack({ points, mount, current }: {
  points: TrackPoint[]
  mount?: { az: number; el: number } | null
  current?: { az: number; el: number } | null
}) {
  const path = points.map((p, i) => `${i ? 'L' : 'M'}${xy(p.az, p.el).map((v) => v.toFixed(1)).join(' ')}`).join(' ')
  const top = points.reduce((a, b) => (b.el > a.el ? b : a), points[0])
  const [ax, ay] = xy(points[0].az, points[0].el)
  const [lx, ly] = xy(points[points.length - 1].az, points[points.length - 1].el)
  const [tx, ty] = xy(top.az, top.el)

  return (
    <svg className="track" viewBox={`0 0 ${SIZE} ${SIZE}`} role="img" aria-label="Trajectoire du passage">
      {[1, 2 / 3, 1 / 3].map((k) => <circle key={k} cx={C} cy={C} r={R * k} className="dial-ring" />)}
      <line x1={C} y1={C - R} x2={C} y2={C + R} className="dial-ring" />
      <line x1={C - R} y1={C} x2={C + R} y2={C} className="dial-ring" />
      {([['N', 0], ['E', 90], ['S', 180], ['O', 270]] as const).map(([label, deg]) => {
        const t = ((deg - 90) * Math.PI) / 180
        return <text key={label} x={C + (R + 13) * Math.cos(t)} y={C + (R + 13) * Math.sin(t)} className="dial-label">{label}</text>
      })}
      <text x={C + 4} y={C - R / 3 - 4} className="track-el">60°</text>
      <text x={C + 4} y={C - (2 * R) / 3 - 4} className="track-el">30°</text>
      <path d={path} className="track-path" />
      <circle cx={ax} cy={ay} r={5} className="track-aos" />
      <circle cx={lx} cy={ly} r={5} className="track-los" />
      <circle cx={tx} cy={ty} r={3.5} className="track-top" />
      {current && current.el >= 0 && (() => {
        const [cx, cy] = xy(current.az, current.el)
        return <g><circle cx={cx} cy={cy} r={7} className="track-now" /><text x={cx + 10} y={cy - 8} className="track-now-label">satellite</text></g>
      })()}
      {mount && (() => {
        const [mx, my] = xy(mount.az, mount.el)
        return <g><circle cx={mx} cy={my} r={6} className="track-mount" /><text x={mx + 9} y={my} className="track-mount-label">monture</text></g>
      })()}
    </svg>
  )
}
