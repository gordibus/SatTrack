import type { CategoryTable } from '../api'

/** Reglage de la categorie de mission de chaque satellite (enregistre dans data/categories.json). */
export function CategoryEditor({ table, onChange }: {
  table: CategoryTable
  onChange: (noradId: number, category: string) => void
}) {
  return (
    <div className="cat-editor">
      <table className="table">
        <thead>
          <tr><th>Satellite</th><th>Orbite</th><th>Modulation</th><th>Catégorie</th><th>Décodage</th></tr>
        </thead>
        <tbody>
          {table.satellites.map((s) => (
            <tr key={s.norad_id}>
              <td><div className="sat">{s.satellite_name}</div><div className="sub mono">#{s.norad_id}</div></td>
              <td>{s.orbit === 'geostationnaire' ? 'Géostationnaire' : 'Défilant'}</td>
              <td className="mono">{s.modulation ?? '—'}</td>
              <td>
                <select value={s.category} onChange={(e) => onChange(s.norad_id, e.target.value)}>
                  {table.categories.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
                </select>
              </td>
              <td>{s.decoder ? <span className="tag tag-dec">{s.decoder.toUpperCase()}</span> : <span className="sub">brut seulement</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="hint">Le décodage suit la catégorie : Météo + LRPT → décodage d'image LRPT. Les autres catégories sont enregistrées en brut (IQ) en attendant leur décodeur.</p>
    </div>
  )
}
