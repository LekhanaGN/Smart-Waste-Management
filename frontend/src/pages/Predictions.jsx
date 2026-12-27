import { useEffect, useMemo, useState } from 'react'
import { Activity, Clock3, Gauge, Target } from 'lucide-react'
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import {
  extractApiError,
  getBins,
  getCollectionPriority,
  getPredictions,
  getReadings,
} from '../services/api'
import StatCard from '../components/StatCard'
import StatusBadge from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import ErrorState from '../components/ErrorState'

export default function Predictions() {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [payload, setPayload] = useState(null)
  const [prioritySummary, setPrioritySummary] = useState(null)
  const [bins, setBins] = useState([])
  const [selected, setSelected] = useState('')
  const [history, setHistory] = useState([])

  async function load() {
    setLoading(true)
    setError('')
    try {
      const [predictionPayload, binPayload, priorityPayload] = await Promise.all([
        getPredictions(),
        getBins(),
        getCollectionPriority(),
      ])
      setPayload(predictionPayload.data || null)
      setBins(binPayload.data || [])
      setPrioritySummary(priorityPayload.data?.summary || null)
      if (!selected && binPayload.data?.length) {
        setSelected(binPayload.data[0].id)
      }
    } catch (err) {
      setError(extractApiError(err))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  useEffect(() => {
    if (!selected) return
    getReadings({ bin_id: selected, limit: 300 })
      .then((r) => setHistory(r.data || []))
      .catch(() => setHistory([]))
  }, [selected])

  const current = useMemo(
    () => payload?.predictions?.find((p) => p.bin_id === selected),
    [payload, selected],
  )
  const trendData = useMemo(
    () =>
      history
        .slice()
        .reverse()
        .map((r) => ({
          time: r.recorded_at
            ? new Date(r.recorded_at).toLocaleDateString(undefined, {
                month: 'short',
                day: 'numeric',
              })
            : '--',
          actual: Number(r.fill_level),
        })),
    [history],
  )

  if (loading) return <LoadingState text="Loading prediction model results..." />
  if (error) return <ErrorState message={error} onRetry={load} />

  const metrics = payload?.model_metrics
  return (
    <div className="page-stack">
      <div className="toolbar">
        <label>
          Selected bin
          <select value={selected} onChange={(e) => setSelected(e.target.value)}>
            {bins.map((b) => (
              <option key={b.id} value={b.id}>
                {b.id} — {b.location_name || 'No location'}
              </option>
            ))}
          </select>
        </label>
        {prioritySummary && (
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <StatusBadge status="CRITICAL" label={`CRITICAL: ${prioritySummary.CRITICAL || 0}`} />
            <StatusBadge status="WARNING" label={`WARNING: ${prioritySummary.WARNING || 0}`} />
            <StatusBadge status="NORMAL" label={`NORMAL: ${prioritySummary.NORMAL || 0}`} />
          </div>
        )}
        <span className="forecast-badge">
          <Clock3 size={15} /> {payload?.forecast_hours || 3}-hour forecast
        </span>
      </div>

      {current ? (
        <>
          {current.status === 'INSUFFICIENT_DATA' && (
            <div className="info-state">
              Insufficient historical readings for {selected} ({current.readings_available} /{' '}
              {current.minimum_readings_required} required for prediction).
            </div>
          )}

          <div className="stats-grid stats-grid-four">
            <StatCard
              title="Current fill"
              value={current.current_fill == null ? '--' : `${current.current_fill}%`}
              icon={Gauge}
            />
            <StatCard
              title="Predicted fill"
              value={current.predicted_fill == null ? '--' : `${current.predicted_fill}%`}
              icon={Activity}
              tone="blue"
            />
            <StatCard
              title="Time to collection"
              value={
                current.estimated_hours_to_80 == null
                  ? 'Not forecast'
                  : `${current.estimated_hours_to_80} h`
              }
              icon={Clock3}
              tone="amber"
            />
            <StatCard
              title="Bin priority"
              value={<StatusBadge status={current.fill_priority} />}
              icon={Target}
              tone="red"
            />
          </div>

          <div className="chart-grid chart-grid-main">
            <article className="chart-card span-2">
              <div className="card-heading">
                <div>
                  <h2>Actual fill trend</h2>
                  <p>{selected} historical readings and predicted future level</p>
                </div>
              </div>
              {trendData.length ? (
                <div className="chart-wrap">
                  <ResponsiveContainer>
                    <LineChart
                      data={[
                        ...trendData,
                        ...(current.predicted_fill != null
                          ? [
                              {
                                time: 'Predicted',
                                actual: null,
                                predicted: current.predicted_fill,
                              },
                            ]
                          : []),
                      ]}
                    >
                      <CartesianGrid strokeDasharray="3 3" vertical={false} />
                      <XAxis dataKey="time" tick={{ fontSize: 11 }} />
                      <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} />
                      <Tooltip />
                      <Legend />
                      <Line
                        type="monotone"
                        dataKey="actual"
                        name="Actual"
                        stroke="#35a96f"
                        strokeWidth={2.5}
                        dot={false}
                      />
                      <Line
                        type="monotone"
                        dataKey="predicted"
                        name="Predicted"
                        stroke="#6475e8"
                        strokeWidth={2.5}
                        strokeDasharray="5 5"
                        dot
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <div className="empty-state">
                  No historical prediction chart data is available.
                </div>
              )}
            </article>
            <article className="chart-card">
              <div className="card-heading">
                <div>
                  <h2>Model metrics</h2>
                  <p>Saved Random Forest evaluation</p>
                </div>
              </div>
              {metrics ? (
                <div className="metrics-list">
                  <div>
                    <span>MAE</span>
                    <strong>{Number(metrics.mae).toFixed(2)}%</strong>
                  </div>
                  <div>
                    <span>RMSE</span>
                    <strong>{Number(metrics.rmse).toFixed(2)}%</strong>
                  </div>
                  <div>
                    <span>R² score</span>
                    <strong>{Number(metrics.r2).toFixed(4)}</strong>
                  </div>
                  <div>
                    <span>Training samples</span>
                    <strong>{metrics.training_samples}</strong>
                  </div>
                  <div>
                    <span>Testing samples</span>
                    <strong>{metrics.testing_samples}</strong>
                  </div>
                </div>
              ) : (
                <div className="empty-state">
                  No model metrics file is available from the backend.
                </div>
              )}
            </article>
          </div>

          <article className="chart-card">
            <div className="card-heading">
              <div>
                <h2>Prediction details</h2>
                <p>Backend-computed collection priority</p>
              </div>
              <StatusBadge status={current.status} />
            </div>
            <dl className="detail-grid detail-grid-wide">
              <div>
                <dt>Growth rate</dt>
                <dd>
                  {current.growth_rate_per_hour == null
                    ? '--'
                    : `${current.growth_rate_per_hour.toFixed(2)}% / hour`}
                </dd>
              </div>
              <div>
                <dt>Readings available</dt>
                <dd>
                  {current.readings_available} / {current.minimum_readings_required} minimum
                </dd>
              </div>
              <div>
                <dt>Forecast timestamp</dt>
                <dd>
                  {current.predicted_for
                    ? new Date(current.predicted_for).toLocaleString()
                    : '--'}
                </dd>
              </div>
              <div>
                <dt>Collection threshold</dt>
                <dd>{payload?.collection_threshold_pct}%</dd>
              </div>
            </dl>
          </article>
        </>
      ) : (
        <div className="empty-state">No prediction is available for this bin.</div>
      )}
    </div>
  )
}
