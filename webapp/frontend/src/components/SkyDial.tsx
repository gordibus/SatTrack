/** Rose des vents : azimut autour (N en haut, sens horaire), hauteur du bord (0) au centre (90). */
export function SkyDial({ azimuth, elevation }: { azimuth: number | null; elevation: number | null }) {
  const size = 220
  const c = size / 2
  const r = c - 22
  const has = azimuth !== null && elevation !== null
  const radius = has ? r * (1 - Math.max(0, Math.min(90, elevation!)) / 90) : 0
  const a = has ? ((azimuth! - 90) * Math.PI) / 180 : 0
  const x = c + radius * Math.cos(a)
  const y = c + radius * Math.sin(a)

  return (
    <svg className="dial" viewBox={`0 0 ${size} ${size}`} role="img" aria-label="Position de la monture">
      {[1, 2 / 3, 1 / 3].map((k) => (
        <circle key={k} cx={c} cy={c} r={r * k} className="dial-ring" />
      ))}
      {Array.from({ length: 12 }, (_, i) => {
        const t = ((i * 30 - 90) * Math.PI) / 180
        return (
          <line key={i} x1={c + (r - 6) * Math.cos(t)} y1={c + (r - 6) * Math.sin(t)}
            x2={c + r * Math.cos(t)} y2={c + r * Math.sin(t)} className="dial-tick" />
        )
      })}
      {(
        [
          ['N', 0],
          ['E', 90],
          ['S', 180],
          ['O', 270],
        ] as const
      ).map(([label, deg]) => {
        const t = ((deg - 90) * Math.PI) / 180
        return (
          <text key={label} x={c + (r + 13) * Math.cos(t)} y={c + (r + 13) * Math.sin(t)} className="dial-label">
            {label}
          </text>
        )
      })}
      {has && (
        <>
          <line x1={c} y1={c} x2={x} y2={y} className="dial-needle" />
          <circle cx={x} cy={y} r={7} className="dial-dot" />
        </>
      )}
      <circle cx={c} cy={c} r={2.5} className="dial-center" />
    </svg>
  )
}
